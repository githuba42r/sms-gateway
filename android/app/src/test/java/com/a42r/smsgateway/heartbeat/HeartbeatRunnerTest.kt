package com.a42r.smsgateway.heartbeat

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.pairing.FakeSims
import com.a42r.smsgateway.sms.FakeApi
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HeartbeatRunnerTest {
    private val api = FakeApi()
    private val src = FakeSources()
    private var interval = 3600
    private val store = HeartbeatStore(MemoryKv()) { 42_000L }
    private var tokenResult = TokenSyncResult.Unchanged
    private var flushes = 0
    private val runner = HeartbeatRunner(
        tokenSync = { api.callLog += "token"; tokenResult },
        flushReports = { api.callLog += "flush"; flushes++ },
        api = api, collector = HeartbeatCollector(src, FakeSims()) { interval }, store = store, now = { 42_000L },
    )

    @Test fun successRecordsTheServerClockSkew() = runTest {
        api.heartbeatResult = HeartbeatOutcome.Ok(45L, 3600)          // server_time is in seconds; the phone says 42 s
        runner.run(0)
        assertEquals(3_000L, store.clockSkewMs())
    }

    @Test fun successWritesLastResultAndSnapshot() = runTest {
        assertEquals(RunOutcome.Done, runner.run(0))
        val r = store.lastResult()!!
        assertEquals(HeartbeatResult.Kind.Ok, r.kind); assertEquals(200, r.http); assertEquals(42_000L, r.timeMs)
        assertEquals(73, store.lastSent()!!.battery)
    }

    @Test fun tokenSyncRunsFirstThenFlushThenHeartbeat() = runTest {
        runner.run(0); assertEquals(listOf("token", "flush", "heartbeat"), api.callLog)
    }

    @Test fun notPairedDoesNothingAtAll() = runTest {
        tokenResult = TokenSyncResult.NotPaired
        assertEquals(RunOutcome.Done, runner.run(0)); assertEquals(listOf("token"), api.callLog); assertNull(store.lastResult())
    }

    @Test fun tokenSyncFailureDoesNotBlockTheHeartbeat() = runTest {
        tokenResult = TokenSyncResult.RetryLater
        assertEquals(RunOutcome.Done, runner.run(0)); assertTrue("heartbeat" in api.callLog)
    }

    @Test fun serverIntervalEchoIsIgnored() = runTest {
        api.heartbeatResult = HeartbeatOutcome.Ok(1L, 86400); interval = 1800
        runner.run(0); assertEquals(1800, api.heartbeats.single().intervalS)
        assertEquals(1800, HeartbeatCollector(src, FakeSims()) { interval }.collect().intervalS)
    }

    @Test fun unauthorizedRecordsAndDoesNotRetry() = runTest {
        api.heartbeatThrow = PairingInvalidException()
        assertEquals(RunOutcome.Done, runner.run(0))
        val r = store.lastResult()!!; assertEquals(HeartbeatResult.Kind.Unauthorized, r.kind); assertEquals(401, r.http)
    }

    @Test fun tokenSync401SkipsTheHeartbeatAndRecordsUnauthorized() = runTest {
        tokenResult = TokenSyncResult.PairingInvalid
        assertEquals(RunOutcome.Done, runner.run(0))
        assertTrue("heartbeat" !in api.callLog); assertEquals(HeartbeatResult.Kind.Unauthorized, store.lastResult()!!.kind)
    }

    @Test fun rateLimitedHonoursRetryAfterWithinBounds() = runTest {
        api.heartbeatResult = HeartbeatOutcome.RateLimited(120)
        assertEquals(RunOutcome.RetryAfter(120), runner.run(0))
        assertEquals(HeartbeatResult.Kind.RateLimited, store.lastResult()!!.kind); assertEquals(429, store.lastResult()!!.http)
        api.heartbeatResult = HeartbeatOutcome.RateLimited(1); assertEquals(RunOutcome.RetryAfter(30), runner.run(0))        // never a hot loop
        api.heartbeatResult = HeartbeatOutcome.RateLimited(999_999); assertEquals(RunOutcome.RetryAfter(3600), runner.run(0))
        api.heartbeatResult = HeartbeatOutcome.RateLimited(null); assertEquals(RunOutcome.RetryAfter(60), runner.run(0))
    }

    @Test fun networkErrorRetriesWithBackoffThenGivesUp() = runTest {
        api.heartbeatResult = HeartbeatOutcome.RetryLater(null)
        assertEquals(RunOutcome.Retry, runner.run(0))
        assertEquals(HeartbeatResult.Kind.Network, store.lastResult()!!.kind)
        assertEquals(RunOutcome.Retry, runner.run(HeartbeatRunner.MAX_ATTEMPTS - 2))
        assertEquals(RunOutcome.Done, runner.run(HeartbeatRunner.MAX_ATTEMPTS - 1))      // bounded: the next period tries again
    }

    @Test fun thrownIoExceptionIsTreatedAsNetworkError() = runTest {
        api.heartbeatThrow = GatewayIoException("io")
        assertEquals(RunOutcome.Retry, runner.run(0)); assertEquals(HeartbeatResult.Kind.Network, store.lastResult()!!.kind)
    }

    @Test fun serverErrorRetriesAndIsRecordedWithStatus() = runTest {
        api.heartbeatResult = HeartbeatOutcome.RetryLater(503)
        assertEquals(RunOutcome.Retry, runner.run(0))
        assertEquals(HeartbeatResult.Kind.ServerError, store.lastResult()!!.kind); assertEquals(503, store.lastResult()!!.http)
    }

    @Test fun definitiveRejectionIsRecordedAndNotRetried() = runTest {
        api.heartbeatResult = HeartbeatOutcome.Rejected(400)
        assertEquals(RunOutcome.Done, runner.run(0)); assertEquals(HeartbeatResult.Kind.Rejected, store.lastResult()!!.kind)
    }

    @Test fun aFailingFlushNeverStopsTheHeartbeat() = runTest {
        val r = HeartbeatRunner({ TokenSyncResult.Unchanged }, { throw IllegalStateException("boom") }, api,
            HeartbeatCollector(src, FakeSims()) { interval }, store) { 1L }
        assertEquals(RunOutcome.Done, r.run(0)); assertEquals(1, api.heartbeats.size)
    }

    /** Task 51 M9: after a removal (wipe already done) the freshly cleared state must stay clean: nothing recorded, no heartbeat. */
    @Test fun removedDuringTokenSyncRecordsNothing() = runTest {
        tokenResult = TokenSyncResult.Removed
        assertEquals(RunOutcome.Done, runner.run(0))
        assertTrue("heartbeat" !in api.callLog); assertNull(store.lastResult())
    }

    /** Task 51 M15: Ping and verify already synced the token: the run reuses that answer instead of a second sync. */
    @Test fun aGivenTokenResultSkipsTheSecondSync() = runTest {
        assertEquals(RunOutcome.Done, runner.run(0, synced = TokenSyncResult.Synced))
        assertEquals(listOf("flush", "heartbeat"), api.callLog)
    }

    /** Task 51 U2: the account row is refreshed after an accepted heartbeat only, and a failure there never changes the outcome. */
    @Test fun anAcceptedHeartbeatRefreshesTheAccountAndNothingElseDoes() = runTest {
        var refreshes = 0
        val r = HeartbeatRunner({ tokenResult }, {}, api, HeartbeatCollector(src, FakeSims()) { interval }, store, { 42_000L },
            accountRefresh = { refreshes++; throw IllegalStateException("x") })
        assertEquals(RunOutcome.Done, r.run(0)); assertEquals(1, refreshes)
        api.heartbeatResult = HeartbeatOutcome.RetryLater(503); r.run(0); assertEquals(1, refreshes)
        api.heartbeatThrow = PairingInvalidException(); r.run(0); assertEquals(1, refreshes)
    }
}
