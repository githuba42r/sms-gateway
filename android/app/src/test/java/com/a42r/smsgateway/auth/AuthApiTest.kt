package com.a42r.smsgateway.auth

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** The three signed device calls of §3.2 over the shared client: path, signature, status mapping. */
class AuthApiTest {
    private val server = MockWebServer()
    private val store = FakeStore()
    private val signer = JcaTestSigner()
    private lateinit var api: OkHttpGatewayApi
    private val ts = 1_800_000_000L

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "devauth", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, GatewayState(memKv()) { 0L }, now = { ts }, allowInsecure = true, elapsedMs = { 0L })
    }
    @After fun down() { server.shutdown() }

    private fun reply(code: Int, body: String) = server.enqueue(MockResponse().setResponseCode(code).setBody(body))

    @Test fun decisionIsASignedPostOfTheExactBody() = runBlocking {
        val body = AuthDecisionBody.json(ring(), AuthChoice.Approve(47, true), ts)
        reply(200, """{"status":"approved"}""")
        assertEquals(AuthDecisionOutcome.Ok("approved"), api.authDecision(RID, body))
        val req = server.takeRequest()
        assertEquals("POST", req.method); assertEquals("/api/v1/device/auth/$RID/decision", req.path)
        assertEquals(String(body), req.body.readUtf8())
        assertEquals(ts.toString(), req.getHeader("X-Device-Timestamp"))
        assertEquals("Bearer devauth", req.getHeader("Authorization"))
        assertTrue(signer.verify(AuthDecisionBody.signedString(RID, body, ts).toByteArray(), req.getHeader("X-Device-Signature")!!))
        assertEquals(AuthDecisionBody.signedString(RID, body, ts), DeviceAuthHeaders.message("POST", req.path!!, body, ts))
    }

    @Test fun decisionStatusMapping() = runBlocking {
        val cases = listOf(
            (200 to """{"status":"denied"}""") to AuthDecisionOutcome.Ok("denied"),
            (409 to """{"error":"already_decided"}""") to AuthDecisionOutcome.Conflict("already_decided"),
            (409 to """{"error":"expired"}""") to AuthDecisionOutcome.Conflict("expired"),
            (410 to """{"error":"expired"}""") to AuthDecisionOutcome.Conflict("expired"),
            (404 to """{"error":"not_found"}""") to AuthDecisionOutcome.NotFound,
            (422 to """{"error":"bad_mobile"}""") to AuthDecisionOutcome.Invalid("bad_mobile"),
            (429 to "{}") to AuthDecisionOutcome.RateLimited(null),
            (503 to "") to AuthDecisionOutcome.RetryLater(503),
            (200 to """{"status":"weird"}""") to AuthDecisionOutcome.RetryLater(200),
        )
        for ((r, want) in cases) { reply(r.first, r.second); assertEquals("$r", want, api.authDecision(RID, "{}".toByteArray())) }
    }

    @Test fun viewAndPending() = runBlocking {
        reply(200, """{"request_id":"$RID","status":"pending","client":"extension","label":"Firefox on Linux","requester":{"ip":"203.0.113.7","ua":"Firefox on Linux"},"ts":1,"exp":2,"account_id":"a","n":47,"st":"$ST","m":null,"server":"h"}""")
        val v = api.authView(RID) as AuthViewOutcome.Ok
        assertEquals("pending", v.status); assertEquals(AuthRequester("extension", "Firefox on Linux", "203.0.113.7", "Firefox on Linux"), v.requester)
        assertEquals("/api/v1/device/auth/$RID", server.takeRequest().path)
        reply(404, "{}"); assertEquals(AuthViewOutcome.NotFound, api.authView(RID))
        assertEquals(AuthViewOutcome.Failed("bad_rid"), api.authView("../../x"))
        reply(200, """{"requests":[{"request_id":"$RID"},5]}""")
        assertEquals(1, (api.authPending() as AuthPendingOutcome.Ok).views.size)
        server.takeRequest(); assertEquals("/api/v1/device/auth/pending", server.takeRequest().path)
        reply(500, ""); assertEquals(AuthPendingOutcome.Failed("http_500"), api.authPending())
    }

    @Test fun requesterTextIsCleaned() {
        val o = kotlinx.serialization.json.Json.parseToJsonElement("""{"client":"evil","label":"Click <here> now!!","requester":{"ip":"not an ip","ua":"A\u0007B"}}""") as kotlinx.serialization.json.JsonObject
        assertEquals(AuthRequester(null, null, null, null), AuthViewText.requester(o))
    }
}
