package com.a42r.smsgateway.doorbell

import com.a42r.smsgateway.DoorbellSealer
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Base64

class DoorbellProcessorTest {
    private val key = ByteArray(32) { (it * 3).toByte() }
    private val store = FakeStore().apply {
        current = Pairing("dev", "auth", Base64.getEncoder().encodeToString(key), "https://sms.example.com", "PEM", null)
    }
    private val state = GatewayState(memKv()) { 1_000_000L }
    private val actions = object : DoorbellActions {
        val calls = mutableListOf<String>()
        override fun enqueueSend() { calls += "send" }
        override fun requestSync() { calls += "sync" }
        override fun requestPing() { calls += "ping" }
    }
    private val p = DoorbellProcessor(store, state, actions)

    private fun ring(type: String = "send", id: String = "j1", url: String = "https://sms.example.com") =
        p.process(DoorbellSealer.doorbell(key, DoorbellSealer.json(type = type, pushId = id, serverUrl = url)))

    @Test fun sendEnqueuesAndRecordsTime() {
        assertEquals(DoorbellResult.Accepted("send"), ring())
        assertEquals(listOf("send"), actions.calls)
        assertEquals(1_000_000L, state.lastDoorbellMs)
    }

    @Test fun syncAndPingDispatch() {
        ring("sync", "a"); ring("ping", "b")
        assertEquals(listOf("sync", "ping"), actions.calls)
    }

    @Test fun trailingSlashOnServerUrlTolerated() {
        assertEquals(DoorbellResult.Accepted("send"), ring(url = "https://sms.example.com/"))
    }

    @Test fun doorbellForAnotherServerIgnored() {
        assertEquals(DoorbellResult.Ignored("wrong_server"), ring(url = "https://evil.example.com"))
        assertEquals(emptyList<String>(), actions.calls)
        assertNull(state.lastDoorbellMs)
        assertEquals(1, state.counter("doorbell_wrong_server"))
    }

    @Test fun duplicatePushIdIgnored() {
        ring(id = "same"); val second = ring(id = "same")
        assertEquals(DoorbellResult.Ignored("duplicate"), second)
        assertEquals(listOf("send"), actions.calls)
        assertEquals(1, state.counter("doorbell_duplicate"))
    }

    @Test fun duplicateMemoryIsBounded() {
        for (n in 0 until 300) ring(id = "id$n")
        assertEquals(true, state.seenCount() <= 200)
        // an old id fell out and can ring again, a recent one cannot
        assertEquals(DoorbellResult.Ignored("duplicate"), ring(id = "id299"))
    }

    @Test fun badCryptoIsSilentlyDropped() {
        val r = p.process(mapOf("p" to "AAAA", "i" to "AAAA"))
        assertEquals(DoorbellResult.Ignored("bad_iv"), r)
        assertEquals(1, state.counter("doorbell_bad_iv"))
        assertEquals(DoorbellResult.Ignored("missing_fields"), p.process(emptyMap()))
    }

    @Test fun unpairedDropsEverything() {
        store.current = null
        assertEquals(DoorbellResult.Ignored("not_paired"), ring())
    }

    @Test fun wrongPushKeyDropped() {
        store.current = store.current!!.copy(pushKeyB64 = Base64.getEncoder().encodeToString(ByteArray(32) { 1 }))
        assertEquals(DoorbellResult.Ignored("bad_ciphertext"), ring())
    }

    @Test fun unknownTypeDroppedNotDispatched() {
        assertEquals(DoorbellResult.Ignored("unknown_type"), ring(type = "wipe"))
        assertEquals(emptyList<String>(), actions.calls)
    }
}
