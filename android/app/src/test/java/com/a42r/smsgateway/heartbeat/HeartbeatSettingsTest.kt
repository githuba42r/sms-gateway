package com.a42r.smsgateway.heartbeat

import androidx.work.WorkInfo
import androidx.work.ExistingWorkPolicy
import com.a42r.smsgateway.data.MemoryKv
import org.junit.Assert.assertEquals
import org.junit.Test

class HeartbeatSettingsTest {
    private val kv = MemoryKv()
    private val scheduled = mutableListOf<Int>()
    private val s = HeartbeatSettings(kv) { scheduled += it }

    @Test fun defaultIsOneHour() { assertEquals(3600, s.intervalS) }

    @Test fun presetsAreTheDocumentedOnesAndAllAboveTheWorkManagerMinimum() {
        assertEquals(listOf(900, 1800, 3600, 10800, 21600, 86400), HeartbeatSettings.PRESETS_S)
        assertEquals(true, HeartbeatSettings.PRESETS_S.all { it >= 900 })
        assertEquals(3600, HeartbeatSettings.DEFAULT_S)
    }

    @Test fun clampTo15MinutesAnd24Hours() {
        assertEquals(900, HeartbeatSettings.clamp(60)); assertEquals(900, HeartbeatSettings.clamp(-5))
        assertEquals(86400, HeartbeatSettings.clamp(1_000_000)); assertEquals(1234, HeartbeatSettings.clamp(1234))
    }

    @Test fun setPersistsClampsAndReschedules() {
        s.intervalS = 10_800
        assertEquals(10_800, HeartbeatSettings(kv) {}.intervalS)          // survives a new instance (a process restart)
        s.intervalS = 30
        assertEquals(900, s.intervalS)
        assertEquals(listOf(10_800, 900), scheduled)
    }

    @Test fun corruptStoredValueFallsBackToDefault() {
        kv.put("interval_s", "banana"); assertEquals(3600, s.intervalS)
        kv.put("interval_s", "5"); assertEquals(900, s.intervalS)
    }

    @Test fun heartbeatNowPolicyNeverChainsAndNeverWaitsOnBackoff() {
        assertEquals(ExistingWorkPolicy.REPLACE, HeartbeatNowPolicy.choose(emptyList()))
        assertEquals(ExistingWorkPolicy.REPLACE, HeartbeatNowPolicy.choose(listOf(WorkInfo.State.ENQUEUED)))     // pending or in backoff: run now
        assertEquals(ExistingWorkPolicy.APPEND_OR_REPLACE, HeartbeatNowPolicy.choose(listOf(WorkInfo.State.RUNNING)))
        assertEquals(ExistingWorkPolicy.KEEP, HeartbeatNowPolicy.choose(listOf(WorkInfo.State.RUNNING, WorkInfo.State.BLOCKED)))
        assertEquals(ExistingWorkPolicy.REPLACE, HeartbeatNowPolicy.choose(listOf(WorkInfo.State.SUCCEEDED, WorkInfo.State.FAILED)))
    }
}

class HeartbeatStoreTest {
    private var t = 5_000L
    private val store = HeartbeatStore(MemoryKv()) { t }

    @Test fun recordsLastResultAndAttempt() {
        store.record(HeartbeatResult(t, HeartbeatResult.Kind.Unauthorized, 401))
        val r = store.lastResult()!!
        assertEquals(HeartbeatResult.Kind.Unauthorized, r.kind); assertEquals(401, r.http); assertEquals(5_000L, r.timeMs)
        assertEquals(5_000L, store.lastAttemptMs())
    }

    @Test fun sentSnapshotKeepsNoSimNumbers() {
        store.saveSent(HeartbeatPayload(50, "wifi", "1", true, 3600, listOf(com.a42r.smsgateway.pairing.SimInfo(2, "+61412345678", "Telco"))))
        val snap = store.lastSent()!!
        assertEquals(50, snap.battery); assertEquals("wifi", snap.network)
        assertEquals(listOf(SimDisplay(2, "Telco", "5678")), snap.sims)
        assertEquals(false, store.dump().contains("61412345678"))
    }

    @Test fun nothingRecordedYet() { assertEquals(null, store.lastResult()); assertEquals(null, store.lastSent()); assertEquals(null, store.lastAttemptMs()) }
}

class HeartbeatStoreLastOkTest {
    private val store = HeartbeatStore(MemoryKv())

    @Test fun lastOkOnlyAdvancesOnSuccess() {
        assertEquals(null, store.lastOkMs())
        store.record(HeartbeatResult(1_000, HeartbeatResult.Kind.Ok, 200)); assertEquals(1_000L, store.lastOkMs())
        store.record(HeartbeatResult(2_000, HeartbeatResult.Kind.Network, null)); assertEquals(1_000L, store.lastOkMs())
        store.record(HeartbeatResult(3_000, HeartbeatResult.Kind.Ok, 200)); assertEquals(3_000L, store.lastOkMs())
    }
}

class HeartbeatStoreSkewTest {
    @Test fun clockSkewRoundTrips() {
        val store = HeartbeatStore(MemoryKv())
        assertEquals(null, store.clockSkewMs())
        store.saveClockSkew(-4_200); assertEquals(-4_200L, store.clockSkewMs())
    }
}
