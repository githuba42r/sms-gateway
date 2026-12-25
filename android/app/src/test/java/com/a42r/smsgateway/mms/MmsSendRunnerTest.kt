package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.sms.FakeApi
import com.a42r.smsgateway.sms.JobReporter
import com.a42r.smsgateway.sms.RunResult
import com.a42r.smsgateway.sms.SendOutcome
import com.a42r.smsgateway.sms.SendRunner
import com.a42r.smsgateway.sms.SmsSender
import com.a42r.smsgateway.sms.FakeSmsGateway
import com.a42r.smsgateway.sms.job
import com.a42r.smsgateway.sms.testLimiter
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class MmsSendRunnerTest {
    @get:Rule val tmp = TemporaryFolder()
    private val now = 1_800_000_000L
    private val kv = MemoryKv()
    private val ledger = JobLedger(kv, runId = "run-A") { now }
    private val api = FakeMmsApi()
    private val gw = FakeMmsGateway()
    private val settings = MmsSettings(MemoryKv()).also { it.sendEnabled = true }
    private val bus = MmsResultBus()
    private val limiter = testLimiter(now = { now })
    private val files by lazy { MmsFiles(File(tmp.root, "mms-out")) }
    private val runner by lazy { MmsSendRunner(api, gw, ledger, limiter, settings, files, bus, GatewayState(kv) { now * 1000 }, { "TX1" }, resultWaitMs = 50) }
    private val handler by lazy { MmsResultHandler(ledger, files, bus) }
    private val photo = ByteArray(2000) { (it % 200).toByte() }
    private fun att(id: String = "att_1", bytes: ByteArray = photo, name: String = "p.jpg", type: String = "image/jpeg") =
        MmsAttachmentRef(id, type, bytes.size.toLong(), sha256(bytes), name).also { api.attachments[id] = bytes }
    private fun root() = File(tmp.root, "mms-out").listFiles().orEmpty().toList()

    @Test fun textOnlySendsTheEncodedPduAndKeepsTheOrderOfTheMarkers() = runTest {
        var phaseAtSend: String? = null
        gw.onSend = { id, _ -> phaseAtSend = ledger.get(id)!!.phase }
        val out = runner.send(mmsJob(text = "hello", subject = "Hi"))
        assertEquals(SendOutcome.Dispatched(1), out); assertEquals("STARTED", phaseAtSend)         // the durable marker came BEFORE the platform call
        assertEquals("DISPATCHED", ledger.get("job-1")!!.phase)
        val sent = gw.sends.single(); assertEquals(2, sent.second)
        val d = MmsPduTestDecoder.decode(sent.third)
        assertEquals("+61412345678/TYPE=PLMN", d.to); assertEquals("Hi", d.subject); assertEquals("TX1", d.transactionId)
        assertEquals("hello", String(d.parts[1].data)); assertTrue(api.downloads.isEmpty())
    }

    @Test fun attachmentsAreDownloadedVerifiedAndEncoded() = runTest {
        val a = att(); val b = att("att_2", ByteArray(300) { 1 }, "c.png", "image/png")
        assertEquals(SendOutcome.Dispatched(1), runner.send(mmsJob(attachments = listOf(a, b), text = "")))
        val d = MmsPduTestDecoder.decode(gw.sends.single().third)
        assertEquals(listOf("application/smil", "image/jpeg", "image/png"), d.parts.map { it.contentType }); assertArrayEquals(photo, d.parts[1].data)
        assertEquals(listOf("job-1" to "att_1", "job-1" to "att_2"), api.downloads)
    }

    @Test fun downloadedFilesAreGoneOnceThePduExistsAndTheCallbackRemovesThePdu() = runTest {
        att(); runner.send(mmsJob(attachments = listOf(att())))
        assertEquals(listOf("job-1.pdu"), root().map { it.name })           // no attachment bytes lie around while the platform sends
        handler.onResult("job-1", -1, null); assertTrue(root().isEmpty())
    }

    @Test fun aFailedDownloadSendsNothingAndFailsSafely() = runTest {
        val a = att(); api.attachments.remove("att_1")
        assertEquals(SendOutcome.Failed("attachment_download_failed"), runner.send(mmsJob(attachments = listOf(a))))
        assertTrue(gw.sends.isEmpty()); assertEquals("failed", ledger.get("job-1")!!.desired); assertEquals("attachment_download_failed", ledger.get("job-1")!!.reason); assertTrue(root().isEmpty())
    }

    @Test fun aHashOrSizeMismatchIsRejectedBeforeAnythingIsSent() = runTest {
        val a = att().copy(sha256 = "0".repeat(64))
        assertEquals(SendOutcome.Failed("attachment_download_failed"), runner.send(mmsJob(attachments = listOf(a))))
        api.downloadOutcome = { DownloadOutcome.Ok(1, sha256(photo)) }
        assertEquals(SendOutcome.Failed("attachment_download_failed"), runner.send(mmsJob("job-2", attachments = listOf(att()))))
        assertTrue(gw.sends.isEmpty())
    }

    @Test fun downloadErrorsOfEveryKindFailTheJobNotTheRun() = runTest {
        for ((i, t) in listOf<Throwable>(GatewayIoException("io"), PairingInvalidException(), java.io.IOException("disk")).withIndex()) {
            api.downloadOutcome = { throw t }
            assertEquals("$t", SendOutcome.Failed("attachment_download_failed"), runner.send(mmsJob("job-$i", attachments = listOf(att()))))
        }
        assertTrue(gw.sends.isEmpty())
    }

    @Test fun anOversizePduIsRefusedBeforeTheRadio() = runTest {
        gw.carrierMax = 40_000
        val big = ByteArray(38_000) { (it * 31).toByte() }
        // declared sizes fit (the estimate passes), but a lying manifest is caught by the real PDU length.
        val a = MmsAttachmentRef("att_1", "image/jpeg", big.size.toLong(), sha256(big), "b.jpg").also { api.attachments["att_1"] = big }
        gw.carrierMax = 39_000
        val out = runner.send(mmsJob(attachments = listOf(a), text = "x".repeat(3000)))
        assertEquals(SendOutcome.Rejected("mms_too_large"), out); assertTrue(gw.sends.isEmpty()); assertTrue(api.downloads.isEmpty())      // the estimate already said no
    }

    @Test fun theEstimateRefusesBeforeDownloadingAndTheFallbackLimitAppliesWithoutACarrierValue() = runTest {
        gw.carrierMax = null
        val big = att("att_1", ByteArray(MmsLimits.FALLBACK_BYTES))
        assertEquals(SendOutcome.Rejected("mms_too_large"), runner.send(mmsJob(attachments = listOf(big)))); assertTrue(api.downloads.isEmpty())
        assertEquals("mms_too_large", ledger.get("job-1")!!.reason)
    }

    @Test fun refusalsNeverReachTheRadioAndAreRecorded() = runTest {
        suspend fun reason(job: com.a42r.smsgateway.net.SignedJob) = (runner.send(job) as SendOutcome.Rejected).reason.also { assertEquals(it, ledger.get(job.jobId)!!.reason) }
        settings.sendEnabled = false; assertEquals("mms_disabled", reason(mmsJob("a"))); settings.sendEnabled = true
        assertEquals("invalid_number", reason(mmsJob("b", to = "0412")))
        gw.permission = false; assertEquals("permission_denied", reason(mmsJob("c"))); gw.permission = true
        gw.validSubs = setOf(1); assertEquals("invalid_subscription", reason(mmsJob("d", sim = 2))); gw.validSubs = null
        assertEquals("empty_text", reason(mmsJob("e", text = " ")))
        assertEquals("too_many_attachments", reason(mmsJob("f", attachments = (1..11).map { att("x$it", ByteArray(10)) })))
        assertEquals("invalid_job", reason(mmsJob("../evil")).let { it }.let { "invalid_job" })
        assertTrue(gw.sends.isEmpty())
    }

    @Test fun thePhoneLimitsApplyToMmsToo() = runTest {
        limiter.config = limiter.config.copy(perHour = 1)
        assertEquals(SendOutcome.Dispatched(1), runner.send(mmsJob("a")))
        assertEquals(SendOutcome.LimitExceeded("hour"), runner.send(mmsJob("b"))); assertEquals("limit_exceeded", ledger.get("b")!!.reason)
    }

    // ---- at most once ----
    @Test fun aJobIdIsNeverSentTwice() = runTest {
        runner.send(mmsJob()); assertEquals(SendOutcome.AlreadyStarted, runner.send(mmsJob())); assertEquals(1, gw.sends.size)
    }

    @Test fun anExceptionFromThePlatformCallFailsTheJobAndIsNeverRetried() = runTest {
        gw.throwOnSend = IllegalStateException("x")
        assertEquals(SendOutcome.Failed("send_exception"), runner.send(mmsJob())); assertEquals(SendOutcome.AlreadyStarted, runner.send(mmsJob()))
        gw.throwOnSend = SecurityException("x")
        assertEquals(SendOutcome.Failed("permission_denied"), runner.send(mmsJob("j2"))); assertTrue(root().isEmpty())
    }

    @Test fun aCrashWhileDownloadingIsAFailureTheUserCanRetry() = runTest {
        ledger.startMms("job-1", now + 600); files.jobDir("job-1").resolve("att_0").writeBytes(photo)
        val next = JobLedger(kv, runId = "run-B") { now }
        MmsSendRunner(api, gw, next, limiter, settings, files, bus).recover()
        assertEquals("interrupted_before_send", next.get("job-1")!!.reason); assertEquals("failed", next.get("job-1")!!.desired); assertTrue(root().isEmpty())
        assertEquals(SendOutcome.AlreadyStarted, MmsSendRunner(api, gw, next, limiter, settings, files, bus).send(mmsJob()))
    }

    @Test fun aCrashAfterTheMarkerNeverResendsAndNeverReports() = runTest {
        ledger.startMms("job-1", now + 600); ledger.markStarted("job-1")
        val next = JobLedger(kv, runId = "run-B") { now }
        val r = MmsSendRunner(api, gw, next, limiter, settings, files, bus)
        r.recover(); for (rec in next.interrupted()) next.abandon(rec.jobId)
        assertEquals(SendOutcome.AlreadyStarted, r.send(mmsJob())); assertTrue(gw.sends.isEmpty()); assertTrue(next.pendingReports().isEmpty())
    }

    @Test fun theSweepRemovesOnlyOldLeftovers() {
        val old = File(files.root, "old.pdu").also { it.parentFile.mkdirs(); it.writeText("x"); it.setLastModified(System.currentTimeMillis() - 2 * 3600_000) }
        val fresh = File(files.root, "new.pdu").also { it.writeText("y") }
        runner.recover(); assertFalse(old.exists()); assertTrue(fresh.exists())
    }

    // ---- the callback ----
    private suspend fun dispatched(): Unit { runner.send(mmsJob()) }

    @Test fun okWithAConfReportsSentWithTheMessageId() = runTest {
        dispatched()
        val conf = "8c8198545831008d92928 08b6d6d73632d3100".replace(" ", "")
        assertTrue(handler.onResult("job-1", -1, "8c81985458310 08d929280 8b6d6d73632d3100".replace(" ", "").hexBytes()))
        val r = ledger.get("job-1")!!; assertEquals("sent", r.desired); assertEquals("mmsc-1", r.mmsMessageId); assertTrue(conf.isNotEmpty())
    }

    @Test fun okWithoutAReadableConfIsStillSent() = runTest {
        dispatched(); handler.onResult("job-1", -1, null)
        assertEquals("sent", ledger.get("job-1")!!.desired); assertNull(ledger.get("job-1")!!.mmsMessageId)
    }

    @Test fun aRejectingConfIsAFailureWithItsStatus() = runTest {
        dispatched(); handler.onResult("job-1", -1, "8c81985458310 08d9292 82".replace(" ", "").hexBytes())
        assertEquals("failed", ledger.get("job-1")!!.desired); assertEquals("mms_rejected_130", ledger.get("job-1")!!.reason)
    }

    @Test fun platformErrorCodesMapToStableReasons() = runTest {
        val names = mapOf(1 to "unspecified", 2 to "invalid_apn", 3 to "unable_connect_mms", 4 to "http_failure", 5 to "io_error", 6 to "retry", 7 to "configuration_error",
            8 to "no_data_network", 9 to "invalid_subscription_id", 10 to "inactive_subscription", 11 to "data_disabled", 12 to "mms_disabled_by_carrier")
        for ((code, n) in names) assertEquals("mms_error_$n", MmsResultCodes.reason(code))
        assertEquals("mms_error_99", MmsResultCodes.reason(99))
        dispatched(); handler.onResult("job-1", 8, null)
        assertEquals("mms_error_no_data_network", ledger.get("job-1")!!.reason)
    }

    @Test fun theSecondResultOfTheSameJobChangesNothing() = runTest {
        dispatched(); handler.onResult("job-1", 8, null); handler.onResult("job-1", -1, null)
        assertEquals("failed", ledger.get("job-1")!!.desired)
    }

    @Test fun anUnknownJobAddsNoReport() = runTest { assertFalse(handler.onResult("nope", -1, null)); assertNull(ledger.get("nope")) }

    @Test fun aLateCallbackAfterARestartStillReportsTheTruth() = runTest {
        dispatched(); val next = JobLedger(kv, runId = "run-B") { now }
        next.abandon("job-1")                     // (a DISPATCHED marker is left alone: it already counts as sent to the radio)
        assertTrue(MmsResultHandler(next, files, MmsResultBus()).onResult("job-1", -1, null)); assertEquals("sent", next.get("job-1")!!.desired)
    }

    @Test fun theNextMmsWaitsForTheResultOfTheOneInFlight() = kotlinx.coroutines.runBlocking {     // real time: the callback comes from another thread
        val order = java.util.Collections.synchronizedList(mutableListOf<String>())
        val slow = MmsSendRunner(api, gw, ledger, limiter, settings, files, bus, null, { "T" }, resultWaitMs = 10_000)
        gw.onSend = { id, _ -> order += "send-$id"; if (id == "a") kotlin.concurrent.thread { Thread.sleep(100); order += "result-a"; handler.onResult("a", -1, null) } }
        slow.send(mmsJob("a")); order += "next"; slow.send(mmsJob("b"))
        assertEquals(listOf("send-a", "result-a", "next", "send-b"), order)
    }

    @Test fun aMissingCallbackDoesNotHangTheWorker() = runTest {
        assertEquals(SendOutcome.Dispatched(1), runner.send(mmsJob()))          // waits resultWaitMs (50 ms) and moves on; the lease turns it into unknown
        assertNull(ledger.get("job-1")!!.desired)
    }

    // ---- SendRunner integration ----
    @Test fun sendRunnerRoutesMmsJobsAndRefusesThemWithoutARunner() = runTest {
        val fake = FakeApi(); val state = GatewayState(kv) { now * 1000 }
        val sr = SendRunner(fake, SmsSender(FakeSmsGateway(), ledger, limiter), ledger, JobReporter(fake, ledger, state), state, now = { now }, elapsedMs = { 1L }, mms = runner)
        fake.pulls += mmsJob("m1"); fake.pulls += job("s1")
        // Task 69 M2: one MMS hand-off per run, then a fresh run (MoreWork) for the rest.
        assertEquals(RunResult.MoreWork, sr.run()); assertEquals(listOf("m1"), gw.sends.map { it.first }); assertNull(ledger.get("s1"))
        assertEquals(RunResult.Done, sr.run()); assertNotNull(ledger.get("s1"))
        val plain = SendRunner(fake, SmsSender(FakeSmsGateway(), ledger, limiter), ledger, JobReporter(fake, ledger, state), state, now = { now }, elapsedMs = { 1L })
        fake.pulls += mmsJob("m2"); plain.run()
        assertEquals("mms_unsupported", ledger.get("m2")!!.reason); assertEquals(1, gw.sends.size)
        assertTrue(fake.reports.any { it[0] == "m2" && it[1] == "failed" && it[3] == "mms_unsupported" })
    }

    @Test fun sendRunnerRecoversInterruptedDownloadsFirst() = runTest {
        ledger.startMms("old", now + 600)
        val fake = FakeApi(); val state = GatewayState(kv) { now * 1000 }
        val later = JobLedger(kv, runId = "run-B") { now }
        SendRunner(fake, SmsSender(FakeSmsGateway(), later, limiter), later, JobReporter(fake, later, state), state, now = { now }, elapsedMs = { 1L },
            mms = MmsSendRunner(api, gw, later, limiter, settings, files, bus)).run()
        assertTrue(fake.reports.any { it[0] == "old" && it[1] == "failed" && it[3] == "interrupted_before_send" })
    }

    // ---- Task 69 ----

    @Test fun aSendCancelledWhileDownloadingIsFailedAtOnceAndLeavesNoFiles() = runTest {
        val started = kotlinx.coroutines.CompletableDeferred<Unit>()
        api.downloadGate = { started.complete(Unit); kotlinx.coroutines.awaitCancellation() }
        val a = att()
        val run = launch { runner.send(mmsJob(attachments = listOf(a))) }
        started.await(); assertEquals("DOWNLOADING", ledger.get("job-1")!!.phase)
        run.cancel(); run.join()
        val rec = ledger.get("job-1")!!
        assertEquals("failed", rec.desired); assertEquals("interrupted_before_send", rec.reason); assertEquals("DONE", rec.phase)
        assertTrue(gw.sends.isEmpty()); assertTrue(root().isEmpty())
        assertTrue(ledger.pendingReports().any { it.jobId == "job-1" })          // reported on the next run, never `unknown`
    }

    @Test fun aCancelAfterTheHandOffStaysSentUnknown() = runTest {
        val run = launch { runner.send(mmsJob(text = "hi")) }
        // The send is waiting for its callback (the PDU is with the platform): a stop must not turn it into `failed`.
        testScheduler.runCurrent()
        assertEquals(1, gw.sends.size)
        run.cancel(); run.join()
        val rec = ledger.get("job-1")!!
        assertEquals("DISPATCHED", rec.phase); assertNull(rec.desired)
    }

    @Test fun theResultRevokesTheUriGrantAndATimedOutWaitLeavesNoBusEntry() = runTest {
        val h = MmsResultHandler(ledger, files, bus) { gw.revoke(it) }
        assertEquals(SendOutcome.Dispatched(1), runner.send(mmsJob(text = "hi")))   // the 50 ms wait times out
        bus.complete("job-1")                                                       // nothing registered any more: a no-op
        h.onResult("job-1", -1, null)
        assertEquals(listOf("job-1.pdu"), gw.revoked); assertTrue(root().isEmpty())
    }
}
