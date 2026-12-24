package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.ContactsPageOutcome
import com.a42r.smsgateway.net.DeviceGoneHandler
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/** The signed `POST /api/v1/device/contacts` against a mock server (docs/api.md). */
class ContactsApiTest {
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val gone = mutableListOf<String>()
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi
    private val page = listOf(Contact("k1", "Zoë 山田", listOf(ContactNumber("+61 400 000 001", "mobile"))))

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 0L }, deviceGone = DeviceGoneHandler { gone += it })
    }
    @After fun down() { server.shutdown() }

    @Test fun postsASignedJsonPage() = runTest {
        server.enqueue(MockResponse().setBody("""{"ok":true,"stored":1,"page_seq":0}"""))
        assertEquals(ContactsPageOutcome.Ok, api.uploadContacts("s".repeat(22), 0, true, page))
        val r = server.takeRequest()
        assertEquals("POST", r.method); assertEquals("/api/v1/device/contacts", r.path)
        assertTrue(r.getHeader("Content-Type")!!.startsWith("application/json")); assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization"))
        val body = r.body.readByteArray()
        val msg = DeviceAuthHeaders.message("POST", "/api/v1/device/contacts", body, now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
        val o = Json.parseToJsonElement(String(body, Charsets.UTF_8)).jsonObject
        assertEquals("true", o["final"]!!.jsonPrimitive.content); assertEquals("Zoë 山田", o["contacts"]!!.jsonArray[0].jsonObject["name"]!!.jsonPrimitive.content)
        assertEquals(ContactsJson.page("s".repeat(22), 0, true, page).toList(), body.toList())      // a resend is byte-identical
    }

    @Test fun mapsStatusCodes() = runTest {
        fun outcome(r: MockResponse): ContactsPageOutcome { server.enqueue(r); return kotlinx.coroutines.runBlocking { api.uploadContacts("s".repeat(22), 1, false, page) } }
        assertEquals(ContactsPageOutcome.RateLimited(120), outcome(MockResponse().setResponseCode(429).setHeader("Retry-After", "120")))
        assertEquals(ContactsPageOutcome.RateLimited(null), outcome(MockResponse().setResponseCode(429)))
        assertEquals(ContactsPageOutcome.Superseded, outcome(MockResponse().setResponseCode(409).setBody("""{"error":"sync_superseded"}""")))
        // Task 51 M2: any other 409 (the server's `conflict` for a concurrent upload) is transient: retried, never a permanent refusal.
        assertEquals(ContactsPageOutcome.RetryLater(409), outcome(MockResponse().setResponseCode(409).setBody("""{"error":"conflict"}""")))
        assertEquals(ContactsPageOutcome.RetryLater(409), outcome(MockResponse().setResponseCode(409)))
        assertEquals(ContactsPageOutcome.Rejected(422), outcome(MockResponse().setResponseCode(422).setBody("""{"error":"bad_contact","detail":"contacts[0]"}""")))
        assertEquals(ContactsPageOutcome.Rejected(413), outcome(MockResponse().setResponseCode(413)))
        assertEquals(ContactsPageOutcome.RetryLater(503), outcome(MockResponse().setResponseCode(503)))
    }

    @Test fun unreachableServerIsATransientFailure() = runTest {
        server.shutdown()
        assertEquals(ContactsPageOutcome.RetryLater(null), api.uploadContacts("s".repeat(22), 0, true, page))
    }

    @Test fun deviceGoneWipesThroughTheSharedHandler() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_revoked"}"""))
        try { api.uploadContacts("s".repeat(22), 0, true, page); fail() } catch (e: DeviceRemovedException) {}
        assertEquals(listOf("dev"), gone)
    }

    @Test fun genericUnauthorizedOnlyMarksThePairingInvalid() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device authentication failed"}"""))
        try { api.uploadContacts("s".repeat(22), 0, true, page); fail() } catch (e: PairingInvalidException) {}
        assertEquals(emptyList<String>(), gone); assertTrue(state.pairingInvalid)
    }
}
