package com.a42r.smsgateway.auth

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * The phone side of the shared phone sign-in contract (docs/test-vectors-phone-auth.json `contract`; the server replays the same
 * section against the real app in server/tests/phoneauth/test_contract.py). The phone must build exactly the decision bodies listed
 * there from the listed view, post them to the listed path, and map every listed answer to the right screen result.
 */
class AuthContractTest {
    private val v = PhoneAuthVectors.load()
    private val c = v.contract
    private val now = c["now"]!!.jsonPrimitive.long
    private val aid = c["account_id"]!!.jsonPrimitive.content
    private val device = c["device"]!!.jsonObject
    private val decisions = device["decision"]!!.jsonObject
    private val viewBody = device["view"]!!.jsonObject["response"]!!.jsonObject["body"]!!.jsonObject

    private val server = MockWebServer()
    private val store = FakeStore()
    private lateinit var api: OkHttpGatewayApi

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "devauth", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, JcaTestSigner(), GatewayState(memKv()) { 0L }, now = { now }, allowInsecure = true, elapsedMs = { 0L })
    }
    @After fun down() { server.shutdown() }

    private fun ring(): AuthRing = (AuthRingParser.fromView(viewBody, now, aid) as AuthParse.Ok).ring
    private fun o(vararg p: String): JsonObject = p.fold(decisions) { acc, k -> acc[k]!!.jsonObject }
    private fun answer(r: JsonObject) = server.enqueue(MockResponse().setResponseCode(r["status"]!!.jsonPrimitive.int)
        .setBody((r["body"] ?: JsonObject(emptyMap())).toString()))
    private fun choice(ch: JsonObject): AuthChoice = when (ch["decision"]!!.jsonPrimitive.content) {
        "approve" -> AuthChoice.Approve(ch["chosen_number"]!!.jsonPrimitive.int, ch["uv"]!!.jsonPrimitive.content.toBoolean())
        else -> AuthChoice.Deny(ch["reason"]!!.jsonPrimitive.content)
    }

    @Test fun theViewParsesToTheRingThePushCarries() {
        val r = ring()
        assertEquals(viewBody["request_id"]!!.jsonPrimitive.content, r.rid)
        assertEquals(viewBody["n"]!!.jsonPrimitive.int, r.n)
        assertEquals(viewBody["m"]!!.jsonPrimitive.content, r.m)
        assertEquals(AuthRequester("extension", "Firefox on Linux", "203.0.113.7", "Firefox on Linux"), AuthViewText.requester(viewBody))
        assertEquals(c["server"]!!.jsonPrimitive.content, viewBody["server"]!!.jsonPrimitive.content)
        assertEquals(decisions["path"]!!.jsonPrimitive.content, AuthDecisionBody.path(r.rid))
        // the server's push_id is "auth-<32 hex>": the phone does not validate its format (only rid/st are base64url)
        val bell = v.root["doorbell"]!!.jsonArray[0].jsonObject["payload"]!!.jsonObject
        assertTrue(bell["push_id"]!!.jsonPrimitive.content.matches(Regex("^auth-[0-9a-f]{32}$")))
        assertTrue(AuthRingParser.fromPush(bell, now, bell["aid"]!!.jsonPrimitive.content) is AuthParse.Ok)
    }

    /** Every decision the phone can send: built by the real sender, posted to the listed path, byte-equal to the contract body. */
    @Test fun decisionBodiesAndAnswerMapping() = runBlocking {
        val want = mapOf("approve" to DecisionResult.Approved, "approve_no_uv" to DecisionResult.Approved, "wrong_number" to DecisionResult.Denied,
            "deny_declined" to DecisionResult.Denied, "deny_not_me" to DecisionResult.Denied)
        for ((name, result) in want) {
            val d = o(name)
            answer(d["response"]!!.jsonObject)
            val sender = AuthDecisionSender(api) { now + d["at"]!!.jsonPrimitive.long }
            assertEquals(name, result, sender.send(ring(), choice(d["choice"]!!.jsonObject)))
            val req = server.takeRequest()
            assertEquals("POST", req.method)
            assertEquals(decisions["path"]!!.jsonPrimitive.content, req.path)
            assertEquals(name, d["body"]!!.jsonPrimitive.content, req.body.readUtf8())
        }
        // the expiry and bad-state bodies are the same builder with a later clock / another state
        val exp = o("expired")
        assertEquals(exp["body"]!!.jsonPrimitive.content, String(AuthDecisionBody.json(ring(), AuthChoice.Approve(ring().n, true), now + exp["at"]!!.jsonPrimitive.long)))
        val bs = o("bad_state")
        assertEquals(bs["body"]!!.jsonPrimitive.content, String(AuthDecisionBody.json(ring().copy(st = "A".repeat(22)), AuthChoice.Approve(ring().n, true), now + bs["at"]!!.jsonPrimitive.long)))
    }

    @Test fun refusalAnswersMapToTheirScreens() = runBlocking {
        val cases = listOf(
            o("replay") to DecisionResult.AlreadyDecided,
            o("expired", "response") to DecisionResult.Expired,
            o("bad_state", "response") to DecisionResult.NotValid,
            o("malformed", "response") to DecisionResult.Rejected,
            o("disabled") to DecisionResult.NotValid,
        )
        for ((resp, want) in cases) {
            answer(resp)
            assertEquals(resp.toString(), want, AuthDecisionSender(api) { now + 20 }.send(ring(), AuthChoice.Approve(ring().n, true)))
            server.takeRequest()
        }
    }

    @Test fun viewAndPendingAnswersParse() = runBlocking {
        val view = device["view"]!!.jsonObject
        answer(view["response"]!!.jsonObject)
        val got = api.authView(ring().rid) as AuthViewOutcome.Ok
        assertEquals("pending", got.status)
        assertEquals(view["request"]!!.jsonObject["path"]!!.jsonPrimitive.content, server.takeRequest().path)
        answer(view["disabled"]!!.jsonObject)
        assertEquals(AuthViewOutcome.NotFound, api.authView(ring().rid)); server.takeRequest()

        val pending = device["pending"]!!.jsonObject
        answer(pending["response"]!!.jsonObject)
        val list = (api.authPending() as AuthPendingOutcome.Ok).views
        assertEquals(pending["request"]!!.jsonObject["path"]!!.jsonPrimitive.content, server.takeRequest().path)
        val rings = list.filter { it["status"]!!.jsonPrimitive.content == "pending" }.map { AuthRingParser.fromView(it, now, aid) }
        assertEquals(listOf<AuthParse>(AuthParse.Ok(ring())), rings)
        answer(pending["disabled"]!!.jsonObject)                         // feature off: 200 with an empty list, not an error
        assertEquals(AuthPendingOutcome.Ok(emptyList()), api.authPending()); server.takeRequest()

        // a decided request's view has st null: the pending sync never turns it into a ring
        val decided = JsonObject(viewBody + mapOf("status" to kotlinx.serialization.json.JsonPrimitive("approved"), "st" to JsonNull))
        assertTrue(AuthRingParser.fromView(decided, now, aid) is AuthParse.Bad)
    }
}
