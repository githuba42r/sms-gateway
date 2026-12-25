package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.sms.FakeApi
import com.a42r.smsgateway.sms.FlushResult
import com.a42r.smsgateway.sms.JobReporter
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The MMS phases of the job ledger and how an MMS result is reported. */
class MmsLedgerTest {
    private val kv = MemoryKv()
    private val a = JobLedger(kv, runId = "run-A") { 100 }

    @Test fun phasesGoDownloadingStartedDispatched() {
        assertTrue(a.startMms("j", 500)); assertEquals("DOWNLOADING", a.get("j")!!.phase); assertEquals("mms", a.get("j")!!.kind)
        assertTrue(a.markStarted("j")); assertEquals("STARTED", a.get("j")!!.phase)
        a.markDispatched("j"); assertEquals("DISPATCHED", a.get("j")!!.phase)
        assertFalse(a.markStarted("j"))                      // only from DOWNLOADING
    }

    @Test fun aJobIdIsNeverStartedTwice() {
        assertTrue(a.startMms("j", 500)); assertFalse(a.startMms("j", 500)); assertFalse(a.start("j", 1, 500))
    }

    @Test fun aCrashWhileDownloadingIsAKnownFailureNotUnknown() {
        a.startMms("j", 500)
        val b = JobLedger(kv, runId = "run-B") { 100 }
        assertEquals(listOf("j"), b.interruptedDownloads().map { it.jobId }); assertTrue(b.interrupted().isEmpty())
        assertTrue(a.interruptedDownloads().isEmpty())       // the live run's own marker is a worker in progress
        b.failInterrupted("j")
        val r = b.get("j")!!; assertEquals("failed", r.desired); assertEquals("interrupted_before_send", r.reason); assertEquals(listOf("j"), b.pendingReports().map { it.jobId })
    }

    @Test fun aCrashAfterTheStartedMarkIsNeverReportedAndNeverRetried() {
        a.startMms("j", 500); a.markStarted("j")
        val b = JobLedger(kv, runId = "run-B") { 100 }
        assertEquals(listOf("j"), b.interrupted().map { it.jobId }); assertTrue(b.interruptedDownloads().isEmpty())
        b.abandon("j")
        assertNull(b.get("j")!!.desired); assertTrue(b.pendingReports().isEmpty()); assertTrue(b.exists("j"))      // the id stays marked: it can never be sent again
    }

    @Test fun aLateCallbackAfterTheAbandonStillReportsTheTruth() {
        a.startMms("j", 500); a.markStarted("j"); a.abandon("j")
        val r = a.applyMmsResult("j", true, null, "mmsc-1")!!
        assertEquals("sent", r.desired); assertEquals("mmsc-1", r.mmsMessageId)
    }

    @Test fun theFirstResultWins() {
        a.startMms("j", 500); a.markStarted("j"); a.markDispatched("j")
        a.applyMmsResult("j", false, "mms_error_no_data_network", null)
        val r = a.applyMmsResult("j", true, null, "x")!!
        assertEquals("failed", r.desired); assertEquals("mms_error_no_data_network", r.reason); assertNull(r.mmsMessageId)
        assertNull(a.applyMmsResult("nope", true, null, null))
        a.start("sms", 1, 5); assertNull(a.applyMmsResult("sms", true, null, null)!!.desired)       // never applies to an SMS job
    }

    @Test fun anMmsReportCarriesTheMessageIdAndNoSegments() = runTest {
        val api = FakeApi(); val reporter = JobReporter(api, a, GatewayState(kv) { 0 })
        a.startMms("j", 500); a.markStarted("j"); a.markDispatched("j"); a.applyMmsResult("j", true, null, "mmsc-1")
        val seen = mutableListOf<List<Any?>>()
        val spy = object : com.a42r.smsgateway.net.GatewayApi by api {
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?, mmsMessageId: String?): com.a42r.smsgateway.net.ReportOutcome {
                seen += listOf(jobId, state, segments, reason, mmsMessageId); return com.a42r.smsgateway.net.ReportOutcome.Accepted
            }
        }
        assertEquals(FlushResult.Done, JobReporter(spy, a, GatewayState(kv) { 0 }).flush())
        assertEquals(listOf(listOf("j", "sent", null, null, "mmsc-1")), seen); assertTrue(a.pendingReports().isEmpty()); assertTrue(reporter.hashCode() != 0)
    }

    @Test fun aFailedMmsReportsItsReasonOnly() = runTest {
        val seen = mutableListOf<List<Any?>>()
        a.startMms("j", 500); a.fail("j", "mms_too_large")
        val spy = object : com.a42r.smsgateway.net.GatewayApi by FakeApi() {
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): com.a42r.smsgateway.net.ReportOutcome {
                seen += listOf(state, segments, reason); return com.a42r.smsgateway.net.ReportOutcome.Accepted
            }
        }
        JobReporter(spy, a, GatewayState(kv) { 0 }).flush()
        assertEquals(listOf(listOf("failed", null, "mms_too_large")), seen)
    }
}
