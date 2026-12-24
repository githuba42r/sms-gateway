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

    @Test fun markSeenOnlyAfterTheSendWorkWasEnqueued() {
        val failing = object : DoorbellActions {
            var fail = true
            override fun enqueueSend() { if (fail) throw IllegalStateException("WorkManager not ready") }
            override fun requestSync() {}; override fun requestPing() {}
        }
        val proc = DoorbellProcessor(store, state, failing)
        val bell = DoorbellSealer.doorbell(key, DoorbellSealer.json(pushId = "retry-me"))
        assertEquals(DoorbellResult.Ignored("enqueue_failed"), proc.process(bell))
        assertEquals(0, state.seenCount())
        failing.fail = false                                   // the server's retry reuses the same push_id and must NOT be deduped
        assertEquals(DoorbellResult.Accepted("send"), proc.process(bell))
        assertEquals(DoorbellResult.Ignored("duplicate"), proc.process(bell))
    }

    private fun withFcm(sender: String) { store.current = store.current!!.copy(fcm = com.a42r.smsgateway.fcm.FcmOptions("p", "a", "k", sender)) }
    private fun bell() = DoorbellSealer.doorbell(key, DoorbellSealer.json(pushId = "from-check"))

    @Test fun messageFromAnotherSenderIdIsDropped() {
        withFcm("42")
        assertEquals(DoorbellResult.Ignored("wrong_sender"), p.process(bell(), from = "999"))
        assertEquals(DoorbellResult.Ignored("wrong_sender"), p.process(bell(), from = null))
        assertEquals(emptyList<String>(), actions.calls); assertEquals(2, state.counter("doorbell_wrong_sender"))
    }

    @Test fun messageFromTheCurrentSenderIdIsAccepted() {
        withFcm("42"); assertEquals(DoorbellResult.Accepted("send"), p.process(bell(), from = "42"))
    }

    @Test fun pingEnqueuesTheHeartbeatNowWorkAndDedupIsStillEnforced() {
        var heartbeatNow = 0; var sends = 0; var syncs = 0
        val real = WorkDoorbellActions(send = { sends++ }, sync = { syncs++ }, heartbeatNow = { heartbeatNow++ })
        val proc = DoorbellProcessor(store, state, real)
        val bell = DoorbellSealer.doorbell(key, DoorbellSealer.json(type = "ping", pushId = "ping-1"))
        assertEquals(DoorbellResult.Accepted("ping"), proc.process(bell))
        assertEquals(DoorbellResult.Ignored("duplicate"), proc.process(bell))
        assertEquals(1, heartbeatNow); assertEquals(0, sends); assertEquals(0, state.counter("ping_doorbell_unhandled"))
        assertEquals(DoorbellResult.Ignored("wrong_server"), proc.process(DoorbellSealer.doorbell(key, DoorbellSealer.json(type = "ping", pushId = "ping-2", serverUrl = "https://evil.example.com"))))
        assertEquals(1, heartbeatNow)
        proc.process(DoorbellSealer.doorbell(key, DoorbellSealer.json(type = "sync", pushId = "s-1")))
        assertEquals(1, syncs); assertEquals(1, heartbeatNow)      // sync is a separate (Task 17) action, not a heartbeat
    }

    @Test fun normalisedStoredUrlMatchesTheServersRawPublicUrl() {
        // The phone stores https://sms.example.com (normalised from the QR); the server rings with its raw PUBLIC_URL.
        assertEquals(DoorbellResult.Accepted("send"), ring(id = "n1", url = "https://SMS.Example.com:443/"))
        assertEquals(DoorbellResult.Accepted("send"), ring(id = "n2", url = "https://sms.example.com:443"))
    }

    @Test fun unparsableOrDifferentPortServerUrlIsWrongServer() {
        assertEquals(DoorbellResult.Ignored("wrong_server"), ring(id = "w1", url = "not a url"))
        assertEquals(DoorbellResult.Ignored("wrong_server"), ring(id = "w2", url = "https://sms.example.com:8443/"))
        assertEquals(DoorbellResult.Ignored("wrong_server"), ring(id = "w3", url = "http://sms.example.com/"))
        assertEquals(DoorbellResult.Ignored("wrong_server"), ring(id = "w4", url = "https://sms.example.com.evil.test/"))
    }

    @Test fun pairedFromAMixedCaseQrUrlThenRungWithTheSameRawUrl() = kotlinx.coroutines.test.runTest {
        val qr = """{"v":1,"server_url":"https://SMS.Example.com:443/","pk":"PEM","token":"tok123","expires":4000000000,
            "fcm":{"projectId":"p","applicationId":"a","apiKey":"k","gcmSenderId":"s"}}"""
        val payload = com.a42r.smsgateway.pairing.PairingPayload.parse(qr, 1000)
        val api = com.a42r.smsgateway.pairing.FakeApi().apply {
            response = Result.success(com.a42r.smsgateway.pairing.RegisterResponse("dev9", "smsgwd_x", Base64.getEncoder().encodeToString(key)))
        }
        val s = FakeStore()
        val repo = com.a42r.smsgateway.pairing.PairingRepository(api, com.a42r.smsgateway.pairing.FakeSigner(),
            com.a42r.smsgateway.fcm.FirebaseBootstrap(com.a42r.smsgateway.pairing.FakeGateway()), s,
            com.a42r.smsgateway.pairing.FakeSims(), "n", "m", nowSeconds = { 1000 })
        assertEquals(true, repo.pair(payload).isSuccess)
        val proc = DoorbellProcessor(s, GatewayState(memKv()), actions)
        val bell = DoorbellSealer.doorbell(key, DoorbellSealer.json(pushId = "qr1", serverUrl = "https://SMS.Example.com:443/"))
        assertEquals(DoorbellResult.Accepted("send"), proc.process(bell, from = "s"))
    }
}
