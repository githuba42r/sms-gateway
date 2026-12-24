package com.a42r.smsgateway.sms

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.DeviceGoneHandler
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.UploadItem
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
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

/** `POST /api/v1/device/messages` and `GET /api/v1/device/sync-cursor` against a mock server (docs/api.md). */
class MessagesApiTest {
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val gone = mutableListOf<String>()
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi
    private val items = listOf(
        UploadItem("a".repeat(64), "in", "Telstra", "Zoë says \"hi\" 😀\n", 3, 1_700_000_000_123L),
        UploadItem("b".repeat(64), "out", "+61400000001", "", null, 1_700_000_001_000L),
    )

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 0L }, deviceGone = DeviceGoneHandler { gone += it })
    }
    @After fun down() { server.shutdown() }

    @Test fun uploadIsASignedJsonBatchInTheDocumentedShape() = runTest {
        server.enqueue(MockResponse().setBody("""{"stored":2,"duplicates":0,"acked":["${"a".repeat(64)}","${"b".repeat(64)}"]}"""))
        assertEquals(MessagesOutcome.Ok(items.map { it.deviceMsgId }), api.uploadMessages(items))
        val r = server.takeRequest()
        assertEquals("POST", r.method); assertEquals("/api/v1/device/messages", r.path)
        assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization")); assertEquals(now.toString(), r.getHeader("X-Device-Timestamp"))
        val body = r.body.readByteArray()
        assertTrue(signer.verify(DeviceAuthHeaders.message("POST", "/api/v1/device/messages", body, now).toByteArray(), r.getHeader("X-Device-Signature")!!))
        val m = Json.parseToJsonElement(String(body, Charsets.UTF_8)).jsonObject["messages"]!!.jsonArray
        val first = m[0].jsonObject
        assertEquals("a".repeat(64), first["device_msg_id"]!!.jsonPrimitive.content)
        assertEquals("in", first["direction"]!!.jsonPrimitive.content)
        assertEquals("Telstra", first["address"]!!.jsonPrimitive.content)
        assertEquals("Zoë says \"hi\" 😀\n", first["body"]!!.jsonPrimitive.content)
        assertEquals("3", first["sim_subscription_id"]!!.jsonPrimitive.content)
        assertEquals("1700000000123", first["ts_ms"]!!.jsonPrimitive.content)
        assertEquals(JsonNull, m[1].jsonObject["sim_subscription_id"])
        assertEquals("", m[1].jsonObject["body"]!!.jsonPrimitive.content)
    }

    @Test fun aResendOfTheSameBatchIsByteIdentical() = runTest {
        server.enqueue(MockResponse().setResponseCode(503)); server.enqueue(MockResponse().setBody("""{"stored":0,"duplicates":2,"acked":[]}"""))
        api.uploadMessages(items); api.uploadMessages(items)
        assertEquals(server.takeRequest().body.readUtf8(), server.takeRequest().body.readUtf8())
    }

    @Test fun onlyTheIdsTheServerListsAreAcked() = runTest {
        server.enqueue(MockResponse().setBody("""{"stored":1,"duplicates":0,"acked":["${"a".repeat(64)}"]}"""))
        assertEquals(MessagesOutcome.Ok(listOf("a".repeat(64))), api.uploadMessages(items))
    }

    @Test fun aSuccessWithoutAnAckListAcksNothing() = runTest {
        server.enqueue(MockResponse().setBody("""{"stored":2}"""))
        assertEquals(MessagesOutcome.Ok(emptyList()), api.uploadMessages(items))
    }

    @Test fun statusMapping() = runTest {
        fun r(code: Int, body: String = "{}", retry: String? = null) = MockResponse().setResponseCode(code).setBody(body).apply { retry?.let { setHeader("Retry-After", it) } }
        server.enqueue(r(409, """{"error":"duplicate"}"""))
        assertEquals(MessagesOutcome.Duplicate, api.uploadMessages(items))
        // Task 51 M1: the server never answers 409 here; a 409 without that explicit code (a proxy, a future error) keeps the batch.
        server.enqueue(r(409, """{"error":"conflict"}"""))
        assertEquals(MessagesOutcome.Rejected(409), api.uploadMessages(items))
        server.enqueue(r(409, "<html>conflict</html>"))
        assertEquals(MessagesOutcome.Rejected(409), api.uploadMessages(items))
        server.enqueue(r(422, """{"error":"bad_body","detail":"messages[1]"}"""))
        assertEquals(MessagesOutcome.Invalid(1, "bad_body"), api.uploadMessages(items))
        server.enqueue(r(422, """{"error":"too_many_messages","detail":"max 100"}"""))
        assertEquals(MessagesOutcome.Invalid(null, "too_many_messages"), api.uploadMessages(items))
        server.enqueue(r(413))
        assertEquals(MessagesOutcome.TooLarge, api.uploadMessages(items))
        server.enqueue(r(429, """{"error":"rate_limited"}""", "42"))
        assertEquals(MessagesOutcome.RateLimited(42), api.uploadMessages(items))
        server.enqueue(r(429))
        assertEquals(MessagesOutcome.RateLimited(null), api.uploadMessages(items))
        server.enqueue(r(400, """{"error":"bad_request"}"""))
        assertEquals(MessagesOutcome.Rejected(400), api.uploadMessages(items))
        server.enqueue(r(404))
        assertEquals(MessagesOutcome.Rejected(404), api.uploadMessages(items))
        server.enqueue(r(500))
        assertEquals(MessagesOutcome.RetryLater(500), api.uploadMessages(items))
        server.shutdown()
        assertEquals(MessagesOutcome.RetryLater(null), api.uploadMessages(items))
    }

    @Test fun deviceUnknownGoesToTheSharedWipeHandler() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_unknown"}"""))
        try { api.uploadMessages(items); fail() } catch (e: DeviceRemovedException) {}
        assertEquals(listOf("dev"), gone)
    }

    @Test fun aGenericUnauthorizedNeverWipes() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device authentication failed"}"""))
        try { api.uploadMessages(items); fail() } catch (e: DeviceRemovedException) { fail("wiped") } catch (e: PairingInvalidException) {}
        assertEquals(emptyList<String>(), gone); assertTrue(state.pairingInvalid)
    }

    // ---- sync cursor ----

    @Test fun syncCursorIsASignedGetWithTheEmptyBodyHashAndNoBody() = runTest {
        server.enqueue(MockResponse().setBody("""{"max_ts_ms":1700000000123}"""))
        assertEquals(CursorOutcome.Ok(1_700_000_000_123L), api.syncCursor())
        val r = server.takeRequest()
        assertEquals("GET", r.method); assertEquals(0L, r.bodySize)
        // The signed path is exactly the request target the server sees (path plus any query string).
        assertEquals("/api/v1/device/sync-cursor", r.path)
        assertTrue(signer.verify(DeviceAuthHeaders.message("GET", r.path!!, ByteArray(0), now).toByteArray(), r.getHeader("X-Device-Signature")!!))
        assertTrue(DeviceAuthHeaders.message("GET", r.path!!, ByteArray(0), now).contains("|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855|"))
    }

    @Test fun signedPathIncludesTheQueryStringVerbatim() {
        // Documented contract (docs/api.md, Notes for client implementers): path + "?" + raw query, query not decoded.
        assertEquals("GET|/api/v1/device/x?a=%20b&c=1|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855|5",
            DeviceAuthHeaders.message("get", "/api/v1/device/x?a=%20b&c=1", ByteArray(0), 5))
    }

    @Test fun syncCursorNullAndErrors() = runTest {
        server.enqueue(MockResponse().setBody("""{"max_ts_ms":null}"""))
        assertEquals(CursorOutcome.Ok(null), api.syncCursor())
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "7"))
        assertEquals(CursorOutcome.RateLimited(7), api.syncCursor())
        server.enqueue(MockResponse().setResponseCode(502))
        assertEquals(CursorOutcome.RetryLater(502), api.syncCursor())
        server.enqueue(MockResponse().setResponseCode(404))
        assertEquals(CursorOutcome.Rejected(404), api.syncCursor())
        server.enqueue(MockResponse().setBody("""{"max_ts_ms":"soon"}"""))
        assertEquals(CursorOutcome.RetryLater(200), api.syncCursor())
    }
}
