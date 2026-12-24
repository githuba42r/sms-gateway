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
    private val ledger = JobLedger(kv) { now }
    private val state = GatewayState(kv) { now * 1000 }
    private val api = FakeApi()
    private val gw = FakeSmsGateway()
    private val reporter = JobReporter(api, ledger, state)
    private val runner = SendRunner(api, SmsSender(gw, ledger), ledger, reporter, state) { now }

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

    @Test fun nearlyExpiredLeaseIsNotSent() = runTest {
        api.pulls += job("late", lease = now + 9)
        assertEquals(RunResult.Done, runner.run())
        assertTrue(gw.calls.isEmpty()); assertTrue(api.reports.isEmpty())
        assertEquals(1, state.counter("lease_too_short"))
    }

    @Test fun leaseWithTenSecondsLeftIsSent() = runTest {
        api.pulls += job("ok", lease = now + 10); runner.run(); assertEquals(1, gw.calls.size)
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

    @Test fun interruptedMarkerWithValidLeaseReportedFailedInterruptedAndNotResent() = runTest {
        ledger.start("dead", 1, now + 60)         // died after the marker, before dispatch
        api.pulls += job("dead", lease = now + 60)
        runner.run()
        assertEquals(listOf<Any?>("dead", "failed", null, "interrupted"), api.reports.single())
        assertTrue(gw.calls.isEmpty())
    }

    @Test fun interruptedMarkerWithExpiredLeaseReportsNothing() = runTest {
        ledger.start("old", 1, now - 5)
        runner.run()
        assertTrue(api.reports.isEmpty()); assertTrue(gw.calls.isEmpty()); assertTrue(ledger.interrupted().isEmpty())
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
            override suspend fun updateFcmToken(token: String) = com.a42r.smsgateway.net.TokenUpdateOutcome.Ok
            override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = throw PairingInvalidException()
        }
        assertEquals(FlushResult.Done, JobReporter(bad, ledger, state).flush())
    }
}
