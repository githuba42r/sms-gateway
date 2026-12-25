package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** What SmsReceiver does with the decoded parts, before it returns: write durably, then schedule the upload. */
class InboundIntakeTest {
    private val dao = FakeOutboxDao()
    private val status = InboundStatusStore(MemoryKv())
    private val clock = Clock()
    private val outbox = testOutbox(dao, status, clock)
    private val state = GatewayState(MemoryKv())
    private val log = mutableListOf<String>()
    private var paired: String? = "dev"
    private val intake = InboundIntake({ paired }, outbox, { log += "schedule:${dao.outbox.size}" }, state)
    private val received = 1_800_000_000_000L

    @Test fun writesBeforeSchedulingTheUpload() {
        assertEquals(1, intake.accept(listOf(SmsPart("+61400000001", "hello", received - 5_000, null)), 4, received))
        val row = dao.outbox.values.single()
        assertEquals(listOf("in", "+61400000001", "hello", 4, received - 5_000), listOf(row.direction, row.address, row.body, row.subId, row.tsMs))
        assertEquals("dev", row.deviceId)
        assertEquals(listOf("schedule:1"), log)           // the row existed when the work was enqueued
        assertEquals(InboundKey.of("in", "+61400000001", received - 5_000, "hello", 4), row.key)
    }

    @Test fun multipartBecomesOneMessage() {
        val parts = listOf(SmsPart("+61400000001", "b", received, ConcatInfo(1, 2, 2)), SmsPart("+61400000001", "a", received, ConcatInfo(1, 2, 1)))
        intake.accept(parts, 1, received)
        assertEquals("ab", dao.outbox.values.single().body)
    }

    @Test fun usesTheSmsTimestampAndFallsBackToReceiveTime() {
        intake.accept(listOf(SmsPart("+61400000001", "no ts", null, null)), 1, received)
        intake.accept(listOf(SmsPart("+61400000001", "zero", 0, null)), 1, received)
        intake.accept(listOf(SmsPart("+61400000001", "future", received + 3 * 86_400_000L, null)), 1, received)
        intake.accept(listOf(SmsPart("+61400000001", "ok", received - 60_000, null)), 1, received)
        assertEquals(mapOf("no ts" to received, "zero" to received, "future" to received, "ok" to received - 60_000),
            dao.outbox.values.associate { it.body to it.tsMs })
    }

    @Test fun invalidSubscriptionIsNullAndAMissingSenderIsLabelled() {
        intake.accept(listOf(SmsPart(null, "x", received, null)), -1, received)
        val r = dao.outbox.values.single()
        assertEquals(null, r.subId); assertEquals("unknown", r.address)
    }

    @Test fun aRedeliveredBroadcastDoesNotScheduleAgain() {
        val p = listOf(SmsPart("+61400000001", "hello", received, null))
        intake.accept(p, 1, received); intake.accept(p, 1, received + 1)
        assertEquals(1, dao.outbox.size); assertEquals(listOf("schedule:1"), log)
    }

    @Test fun notPairedStoresNothing() {
        paired = null
        assertEquals(0, intake.accept(listOf(SmsPart("+61400000001", "hello", received, null)), 1, received))
        assertTrue(dao.outbox.isEmpty()); assertTrue(log.isEmpty()); assertEquals(1, state.counter("inbound_unpaired"))
    }

    @Test fun nothingDecodableStoresNothing() {
        assertEquals(0, intake.accept(emptyList(), 1, received)); assertTrue(log.isEmpty())
    }

    /** Task 51 I1: a burst of SMS right after unlock while the Keystore is busy: the pairing store cannot be read, the message is kept. */
    @Test fun anUnreadablePairingStoreStillKeepsTheMessage() {
        val st = GatewayState(MemoryKv()).apply { pairedDeviceId = "dev" }
        val down = object : com.a42r.smsgateway.data.PairingStore by com.a42r.smsgateway.pairing.FakeStore() {
            override val available = false
            override fun load(): com.a42r.smsgateway.data.Pairing? = null
        }
        val i = InboundIntake({ com.a42r.smsgateway.data.PairedDeviceId.resolve(down, st) }, outbox, { log += "schedule" }, st)
        assertEquals(1, i.accept(listOf(SmsPart("+61400000001", "hello", received, null)), 1, received))
        assertEquals("dev", dao.outbox.values.single().deviceId)
        assertEquals(0, st.counter("inbound_unpaired"))
    }

    /** Task 69 M5: a cold receiver does not open the encrypted store when the plain copy answers. */
    @Test fun aNotYetOpenedStoreIsNotOpenedWhenThePlainCopyExists() {
        val st = GatewayState(MemoryKv()).apply { pairedDeviceId = "dev" }
        var opened = 0
        val cold = object : com.a42r.smsgateway.data.PairingStore by com.a42r.smsgateway.pairing.FakeStore() {
            override val opened = false
            override val available: Boolean get() { opened++; return true }
            override fun load(): com.a42r.smsgateway.data.Pairing? { opened++; return null }
        }
        assertEquals("dev", com.a42r.smsgateway.data.PairedDeviceId.resolve(cold, st)); assertEquals(0, opened)
        // Without a copy the store decides, as before ("readable and unpaired" is unpaired).
        st.pairedDeviceId = null
        assertEquals(null, com.a42r.smsgateway.data.PairedDeviceId.resolve(cold, st)); assertTrue(opened > 0)
        // Once open, a readable store wins over a copy.
        val warm = object : com.a42r.smsgateway.data.PairingStore by com.a42r.smsgateway.pairing.FakeStore() {}
        st.pairedDeviceId = "stale"
        assertEquals(null, com.a42r.smsgateway.data.PairedDeviceId.resolve(warm, st))
    }
}
