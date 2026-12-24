package com.a42r.smsgateway.net

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.data.EncryptedPairingStore
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.heartbeat.HeartbeatPayload
import com.a42r.smsgateway.memKv
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

/** Task 47: account.display from the heartbeat reply is stored with the pairing (one blob write). */
class AccountDisplayTest {
    private val server = MockWebServer().apply { start() }
    private val store = EncryptedPairingStore(MemoryKv()).apply {
        save(Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), "PEM", null, "tok"))
    }
    private val api = OkHttpGatewayApi(store, JcaTestSigner(), GatewayState(memKv()) { 0L }, now = { 1_800_000_000L }, allowInsecure = true, elapsedMs = { 0L })
    private val payload = HeartbeatPayload(50, "wifi", "1", true, 3600, null)
    @After fun down() { server.shutdown() }

    private fun beat(body: String) = runTest { server.enqueue(MockResponse().setBody(body)); api.heartbeat(payload) }

    @Test fun heartbeatReplyStoresTheMaskedAccountKeepingTheRestOfThePairing() {
        beat("""{"server_time":1,"interval_s":3600,"account":{"display":"ph…@aspedia.net"}}""")
        val p = store.load()!!
        assertEquals("ph…@aspedia.net", p.accountDisplay); assertEquals("smsgwd_secret", p.deviceAuth); assertEquals("tok", p.fcmToken)
    }

    @Test fun absentOrMalformedAccountKeepsWhatWasStored() {
        beat("""{"server_time":1,"account":{"display":"a…@x.org"}}""")
        for (b in listOf("""{"server_time":1}""", """{"server_time":1,"account":null}""", """{"account":{"display":""}}""", """{"account":{"display":5}}""", "not json"))
            beat(b)
        assertEquals("a…@x.org", store.load()!!.accountDisplay)
    }

    @Test fun aChangedAccountReplacesTheOldOne() {
        beat("""{"account":{"display":"a…@x.org"}}"""); beat("""{"account":{"display":"b…@y.org"}}""")
        assertEquals("b…@y.org", store.load()!!.accountDisplay)
    }

    @Test fun blobRoundTripsAccountAndNeverStoresTheRepairedFlag() {
        store.save(Pairing("d2", "a", "k", "https://s.example", "PEM", null, null, accountDisplay = "q…", repaired = true))
        assertEquals("q…", store.load()!!.accountDisplay); assertFalse(store.load()!!.repaired)
    }

    @Test fun updateIsForTheNamedDeviceOnly() {
        assertFalse(store.updateAccountDisplay("other", "z…")); assertEquals(null, store.load()!!.accountDisplay)
    }
}
