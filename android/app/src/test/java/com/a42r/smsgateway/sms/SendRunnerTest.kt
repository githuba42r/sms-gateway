package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.PartKind
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.ManifestSignatureException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SendRunnerTest {
    private val now = 1_800_000_000L
    private val kv = memKv()
    private var elapsed = 1_000_000L
    private var wall = now
    private val ledger = JobLedger(kv, runId = "run-A") { now }
    private val state = GatewayState(kv) { now * 1000 }
    private val api = FakeApi()
    private val gw = FakeSmsGateway()
    private val reporter = JobReporter(api, ledger, state)
    private val runner = SendRunner(api, SmsSender(gw, ledger, testLimiter()), ledger, reporter, state, now = { wall }, elapsedMs = { elapsed })

    @Test fun noJobIsDone() = runTest {
        assertEquals(RunResult.Done, runner.run()); assertEquals(1, api.pullCount)
    }

    @Test fun pullsUntilNoContentAndSendsEach() = runTest {
        api.pulls += job("a"); api.pulls += job("b")
        assertEquals(RunResult.Done, runner.run())
        assertEquals(listOf("a", "b"), gw.calls.map { it[0] }); assertEquals(3, api.pullCount)
        assertEquals(emptyList<Any>(), api.reports)         // sent report comes from the result receiver
        assertEquals("sending", state.lastJobState)
    }

    @Test fun loopIsBoundedAtFiveJobs() = runTest {
        var n = 0
        api.endless = { job("j${n++}") }
        assertEquals(RunResult.MoreWork, runner.run())
        assertEquals(5, gw.calls.size); assertEquals(5, api.pullCount)
    }

    @Test fun unauthorizedStopsAndReportsNothing() = runTest {
        api.pulls += PairingInvalidException()
        assertEquals(RunResult.Done, runner.run()); assertTrue(api.reports.isEmpty()); assertTrue(gw.calls.isEmpty())
    }

    @Test fun signatureMismatchDiscardsJobWithoutSendingOrReporting() = runTest {
        api.pulls += ManifestSignatureException("x")
        assertEquals(RunResult.Done, runner.run()); assertTrue(gw.calls.isEmpty()); assertTrue(api.reports.isEmpty())
    }

    @Test fun networkErrorOnPullAsksForRetry() = runTest {
        api.pulls += GatewayIoException("503")
        assertEquals(RunResult.Retry, runner.run())
    }

    // ---- B1: the lease is measured against the SERVER clock (Date header + elapsed time), not the phone's wall clock ----
    private fun pulled(lease: Long, serverDate: Long?, at: Long = elapsed, id: String = "late") = job(id, lease = lease).copy(serverDateS = serverDate, receivedAtMs = at)

    @Test fun nearlyExpiredLeaseIsNotSentAndReportedFailedLeaseTooShort() = runTest {
        api.pulls += pulled(now + 9, now)
        assertEquals(RunResult.Done, runner.run())
        assertTrue(gw.calls.isEmpty())
        assertEquals(listOf<Any?>("late", "failed", null, "lease_too_short"), api.reports.single())
        assertEquals(1, state.counter("lease_too_short"))
    }

    @Test fun leaseWithTenSecondsLeftIsSent() = runTest {
        api.pulls += pulled(now + 10, now, id = "ok"); runner.run(); assertEquals(1, gw.calls.size)
    }

    @Test fun aFastPhoneClockDoesNotSkipJobsAnymore() = runTest {
        wall = now + 250                                  // phone 250 s fast: still inside the server's +-300 s auth window
        api.pulls += pulled(now + 120, now, id = "fast")
        runner.run()
        assertEquals(1, gw.calls.size); assertTrue(api.reports.isEmpty())
    }

    @Test fun aSlowPhoneClockDoesNotSendWithAnExpiredLease() = runTest {
        wall = now - 250
        api.pulls += pulled(now + 5, now, id = "slow")
        runner.run()
        assertTrue(gw.calls.isEmpty()); assertEquals("lease_too_short", api.reports.single()[3])
    }

    @Test fun elapsedTimeSincePullIsCounted() = runTest {
        api.pulls += pulled(now + 120, now, at = elapsed - 115_000, id = "aged")      // pulled 115 s ago: 5 s left
        runner.run()
        assertTrue(gw.calls.isEmpty()); assertEquals("lease_too_short", api.reports.single()[3])
    }

    @Test fun missingDateHeaderFallsBackToTheWallClock() = runTest {
        api.pulls += pulled(now + 5, null, id = "nodate"); runner.run()
        assertTrue(gw.calls.isEmpty()); assertEquals("lease_too_short", api.reports.single()[3])
    }

    @Test fun rejectedJobsAreReportedFailedWithReason() = runTest {
        api.pulls += job("e", text = ""); api.pulls += job("n", to = "0412")
        gw.permission = true; runner.run()
        assertEquals(listOf(listOf<Any?>("e", "failed", null, "empty_text"), listOf<Any?>("n", "failed", null, "invalid_number")), api.reports)
        assertTrue(gw.calls.isEmpty())
    }

    @Test fun permissionDeniedReportedFailed() = runTest {
        gw.permission = false; api.pulls += job()
        runner.run()
        assertEquals(listOf<Any?>("job-1", "failed", null, "permission_denied"), api.reports.single())
    }

    @Test fun duplicatePullWithMarkerDoesNotSendAgain() = runTest {
        api.pulls += job(); api.pulls += job()
        runner.run()
        assertEquals(1, gw.calls.size)
    }

    // ---- B3: a STARTED marker left by another process run is ABANDONED and nothing is reported (server: lease expiry -> unknown) ----
    private fun deadRun(id: String, lease: Long) { JobLedger(kv, runId = "run-DEAD") { now }.start(id, 1, lease) }

    @Test fun startedMarkerFromADeadRunIsAbandonedNotReportedAndNotResent() = runTest {
        deadRun("dead", now + 60)                              // died after the marker, before/while calling SmsManager
        api.pulls += pulled(now + 60, now, id = "dead")        // the server (or a retry) hands the same job out again
        runner.run()
        assertTrue(api.reports.isEmpty()); assertTrue(gw.calls.isEmpty())
        assertTrue(ledger.interrupted().isEmpty()); assertEquals("DONE", ledger.get("dead")!!.phase); assertEquals(null, ledger.get("dead")!!.desired)
        assertEquals(1, state.counter("interrupted_abandoned"))
    }

    @Test fun startedMarkerWithExpiredLeaseIsAlsoAbandonedSilently() = runTest {
        deadRun("old", now - 5); runner.run()
        assertTrue(api.reports.isEmpty()); assertTrue(gw.calls.isEmpty()); assertTrue(ledger.interrupted().isEmpty())
    }

    @Test fun aLiveWorkersStartedMarkerIsNeverTreatedAsInterrupted() = runTest {
        ledger.start("live", 1, now + 60)                      // same process run: another worker is between marker and dispatch
        runner.run()
        assertEquals("STARTED", ledger.get("live")!!.phase); assertTrue(api.reports.isEmpty())
        assertEquals(0, state.counter("interrupted_abandoned"))
    }

    @Test fun twoRunnersInTheSameProcessDoNotAbandonEachOther() = runTest {
        val api2 = FakeApi(); val ledger2 = JobLedger(kv, runId = "run-A") { now }
        val runner2 = SendRunner(api2, SmsSender(gw, ledger2, testLimiter()), ledger2, JobReporter(api2, ledger2, state), state, now = { wall }, elapsedMs = { elapsed })
        ledger.start("mid", 1, now + 60)
        runner2.run()
        assertEquals("STARTED", ledger.get("mid")!!.phase)
    }

    @Test fun crashAfterDispatchLeavesDispatchedRecordForTheReceiver() = runTest {
        JobLedger(kv, runId = "run-DEAD") { now }.apply { start("sent-ok", 1, now + 60); markDispatched("sent-ok") }
        runner.run()
        assertEquals("DISPATCHED", ledger.get("sent-ok")!!.phase); assertTrue(api.reports.isEmpty())
    }

    @Test fun recordFromBeforeRunIdsExistedCountsAsAnotherRun() = runTest {
        kv.put("job.legacy", """{"jobId":"legacy","leaseExpires":${now + 60},"total":1,"parts":"-","phase":"STARTED","startedAt":1}""")
        runner.run()
        assertEquals("DONE", ledger.get("legacy")!!.phase); assertTrue(api.reports.isEmpty())
    }

    @Test fun dispatchedJobsAreNotTreatedAsInterrupted() = runTest {
        ledger.start("d", 1, now + 60); ledger.markDispatched("d")
        runner.run(); assertTrue(api.reports.isEmpty())
    }

    @Test fun reporterSendsSentBeforeDeliveredAndMarksReported() = runTest {
        ledger.start("j", 1, now + 60); ledger.markDispatched("j")
        ledger.applyPart("j", PartKind.SENT, 0, -1); ledger.applyPart("j", PartKind.DELIVERED, 0, -1)
        assertEquals(FlushResult.Done, reporter.flush())
        assertEquals(listOf("sent", "delivered"), api.reports.map { it[1] })
        assertEquals(Segments(1, 0, 1, 0), api.reports.last()[2])
        assertTrue(ledger.pendingReports().isEmpty())
        assertEquals("delivered", state.lastJobState)
    }

    @Test fun reportRetryKeepsPendingWithSameState() = runTest {
        ledger.start("j", 1, now + 60); ledger.markDispatched("j"); ledger.applyPart("j", PartKind.SENT, 0, -1)
        api.reportResult = ReportOutcome.RetryLater
        assertEquals(FlushResult.Retry, reporter.flush())
        api.reportResult = ReportOutcome.Accepted
        assertEquals(FlushResult.Done, reporter.flush())
        assertEquals(listOf("sent", "sent"), api.reports.map { it[1] })
    }

    @Test fun rejectedReportIsDroppedNotRetriedForever() = runTest {
        ledger.start("j", 1, now + 60); ledger.markDispatched("j"); ledger.applyPart("j", PartKind.SENT, 0, -1)
        api.reportResult = ReportOutcome.Rejected(409)
        assertEquals(FlushResult.Done, reporter.flush()); assertTrue(ledger.pendingReports().isEmpty())
    }

    @Test fun pairingInvalidOnReportStopsFlush() = runTest {
        ledger.fail("j", "x", 5)
        val bad = object : com.a42r.smsgateway.net.GatewayApi {
            override suspend fun pullJob() = null
            override suspend fun heartbeat(payload: com.a42r.smsgateway.heartbeat.HeartbeatPayload): com.a42r.smsgateway.net.HeartbeatOutcome = com.a42r.smsgateway.net.HeartbeatOutcome.RetryLater(null)
            override suspend fun updateFcmToken(token: String) = com.a42r.smsgateway.net.TokenUpdateOutcome.Ok
            override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<com.a42r.smsgateway.contacts.Contact>) = com.a42r.smsgateway.net.ContactsPageOutcome.Ok
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = throw PairingInvalidException()
            override suspend fun uploadMessages(items: List<com.a42r.smsgateway.net.UploadItem>) = com.a42r.smsgateway.net.MessagesOutcome.RetryLater(null)
            override suspend fun syncCursor() = com.a42r.smsgateway.net.CursorOutcome.RetryLater(null)
            override suspend fun account(): com.a42r.smsgateway.net.AccountOutcome = com.a42r.smsgateway.net.AccountOutcome.Failed("none")
        }
        assertEquals(FlushResult.Done, JobReporter(bad, ledger, state).flush())
    }

    // ---- B5 hardening ----
    @Test fun reportThatThrowsInsecureServerNeverKillsTheRun() = runTest {
        ledger.fail("p", "x", now + 5)
        val bad = object : com.a42r.smsgateway.net.GatewayApi by api {
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = throw com.a42r.smsgateway.net.InsecureServerException()
        }
        val r = SendRunner(bad, SmsSender(gw, ledger, testLimiter()), ledger, JobReporter(bad, ledger, state), state, now = { wall }, elapsedMs = { elapsed })
        assertEquals(RunResult.Done, r.run())
    }

    @Test fun anyUnexpectedReportExceptionNeverKillsTheRun() = runTest {
        ledger.fail("p", "x", now + 5)
        val bad = object : com.a42r.smsgateway.net.GatewayApi by api {
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = throw IllegalStateException("boom")
        }
        val r = SendRunner(bad, SmsSender(gw, ledger, testLimiter()), ledger, JobReporter(bad, ledger, state), state, now = { wall }, elapsedMs = { elapsed })
        api.pulls += pulled(now + 120, now, id = "after")
        assertEquals(RunResult.Done, r.run())                                   // must not throw, and the run goes on
        assertEquals(1, gw.calls.size)                                         // the job pulled after the failing flush is still sent
        assertTrue(state.counter("report_error") >= 1)
        assertTrue(ledger.pendingReports().any { it.jobId == "p" })           // nothing lost: the report worker retries it
    }

    @Test fun invalidSubscriptionIsReportedFailed() = runTest {
        gw.validSubscriptions = setOf(1); api.pulls += pulled(now + 120, now, id = "sim9").copy(simSubscriptionId = 9)
        runner.run()
        assertEquals(listOf<Any?>("sim9", "failed", null, "invalid_subscription"), api.reports.single()); assertTrue(gw.calls.isEmpty())
    }

    @Test fun limitExceededIsReportedFailedAndRecordedForTheUi() = runTest {
        api.pulls += pulled(now + 120, now, id = "prem").copy(to = "+19005551234")
        runner.run()
        assertEquals(listOf<Any?>("prem", "failed", null, "limit_exceeded"), api.reports.single())
        assertTrue(gw.calls.isEmpty()); assertEquals("premium", state.lastLimit); assertEquals(1, state.counter("limit_exceeded"))
    }

    @Test fun storageFailureIsReportedFailedBestEffortAndNothingIsSent() = runTest {
        val failing = object : com.a42r.smsgateway.data.KeyValueStore by kv { override fun put(key: String, value: String) = if (key.startsWith("job.")) false else kv.put(key, value) }
        val l2 = JobLedger(failing, runId = "run-A") { now }
        val r = SendRunner(api, SmsSender(gw, l2, testLimiter()), l2, JobReporter(api, l2, state), state, now = { wall }, elapsedMs = { elapsed })
        api.pulls += pulled(now + 120, now, id = "nodisk")
        r.run()
        assertTrue(gw.calls.isEmpty()); assertEquals(listOf<Any?>("nodisk", "failed", null, "storage_failed"), api.reports.single())
    }
}
