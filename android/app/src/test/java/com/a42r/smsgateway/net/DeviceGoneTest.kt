package com.a42r.smsgateway.net

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.heartbeat.HeartbeatPayload
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Task 47: the ONE shared handler: wipe exactly on 401 + device_unknown|device_revoked, at every signed call site. */
class DeviceGoneTest {
    private val server = MockWebServer()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val gone = mutableListOf<String>()
    private lateinit var api: OkHttpGatewayApi
    private val secret = "smsgwd_secret_value"

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", secret, "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, JcaTestSigner(), state, now = { 1_800_000_000L }, allowInsecure = true, elapsedMs = { 0L },
            deviceGone = DeviceGoneHandler { gone += it })
    }
    @After fun down() { server.shutdown() }

    private val calls: Map<String, suspend () -> Any?> = mapOf(
        "heartbeat" to { api.heartbeat(HeartbeatPayload(50, "wifi", "1", true, 3600, null)) },
        "pull" to { api.pullJob() },
        "report" to { api.report("job-1", "sent", null, null) },
        "fcm-token" to { api.updateFcmToken("tok") },
        "contacts" to { api.uploadContacts("s".repeat(22), 0, true, emptyList()) },
        "messages" to { api.uploadMessages(listOf(UploadItem("k".repeat(64), "in", "+61400000001", "b", null, 1L))) },
        "cursor" to { api.syncCursor() },
        "account" to { api.account() },
        // phone sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §3.2): the same shared handler
        "auth-pending" to { api.authPending() },
        "auth-view" to { api.authView("rq_AbCdEfGhIjKlMnOpQrSt") },
        "auth-decision" to { api.authDecision("rq_AbCdEfGhIjKlMnOpQrSt", "{}".toByteArray()) },
    )

    private fun respond(status: Int, body: String) = MockResponse().setResponseCode(status).setBody(body)

    /** Runs [call] against one canned reply; returns true when the device-gone handler fired. */
    private fun wiped(name: String, r: MockResponse): Boolean {
        gone.clear(); state.pairingInvalid = false
        server.enqueue(r)
        val result = runCatching { kotlinx.coroutines.runBlocking { calls.getValue(name)() } }
        val fired = gone.isNotEmpty()
        assertEquals("$name: removed exception iff handler", fired, result.exceptionOrNull() is DeviceRemovedException)
        if (fired) { assertEquals(listOf("dev"), gone); assertFalse("a wipe is not a generic invalid flag", state.pairingInvalid) }
        return fired
    }

    @Test fun wipesExactlyForTheTwoCodesAtEveryCallSite() {
        for (name in calls.keys) {
            assertTrue("$name unknown", wiped(name, respond(401, """{"error":"device_unknown"}""")))
            assertTrue("$name revoked", wiped(name, respond(401, """{"error":"device_revoked"}""")))
            assertTrue("$name with extra fields", wiped(name, respond(401, """{"error":"device_unknown","hint":"x"}""")))
        }
    }

    @Test fun neverWipesOnAnyOtherCodeOrBody() {
        val bodies = listOf(
            """{"error":"device authentication failed"}""", """{"error":"bad_signature"}""", """{"error":"clock_skew"}""", """{"error":"device_blocked"}""",
            """{"error":"Device_Unknown"}""", """{"error":"device_unknown "}""", """{"error":" device_unknown"}""", """{"error":"device_unknown_x"}""",
            """{"error":"xdevice_revoked"}""", """{"error":["device_unknown"]}""", """{"error":{"code":"device_unknown"}}""", """{"error":null}""",
            """{"error":1}""", """{"message":"device_unknown"}""", """{"detail":"device_unknown","error":"x"}""", """device_unknown""", """"device_unknown"""",
            """["device_unknown"]""", """<html>device_unknown device_revoked</html>""", "", "{", """{"error":"this device_unknown is not it"}""",
            """{"error":"device_unknown"}""".padEnd(100_000, ' ') + "x",
        )
        for (name in calls.keys) for (b in bodies) assertFalse("$name 401 [${b.take(60)}]", wiped(name, respond(401, b)))
    }

    @Test fun neverWipesOnOtherStatusesEvenWithTheRightBody() {
        val body = """{"error":"device_unknown"}"""
        for (name in calls.keys) for (status in listOf(200, 201, 204, 302, 400, 402, 403, 404, 409, 410, 422, 429, 500, 502, 503))
            assertFalse("$name $status", wiped(name, respond(status, body)))
        for (name in calls.keys) assertFalse("$name revoked body on 403", wiped(name, respond(403, """{"error":"device_revoked"}""")))
    }

    @Test fun neverWipesOnNetworkErrors() {
        for (name in calls.keys) {
            assertFalse("$name disconnect", wiped(name, MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START)))
            assertFalse("$name mid-body", wiped(name, MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY).setResponseCode(401).setBody("""{"error":"device_unknown"}""")))
        }
    }

    @Test fun aRedirectIsNeverFollowedSoOnlyThePairedServerCanTriggerAWipe() {
        val other = MockWebServer().apply { start(); enqueue(respond(401, """{"error":"device_unknown"}""")) }
        try {
            for (name in calls.keys) assertFalse(name, wiped(name, MockResponse().setResponseCode(307).setHeader("Location", other.url("/x").toString())))
            assertEquals(0, other.requestCount)
        } finally { other.shutdown() }
    }

    @Test fun nonHttpsStoredUrlIsRefusedBeforeAnyRequest() = runTest {
        val strict = OkHttpGatewayApi(store, JcaTestSigner(), state, now = { 1L }, elapsedMs = { 0L }, deviceGone = DeviceGoneHandler { gone += it })
        for (c in listOf<suspend () -> Any?>({ strict.pullJob() }, { strict.updateFcmToken("t") })) {
            val e = runCatching { c() }.exceptionOrNull(); assertTrue(e is InsecureServerException)
        }
        assertEquals(0, server.requestCount); assertTrue(gone.isEmpty())
    }

    /** Task 51 M18: a generic 401 on ANY signed call (the outbox upload retries it with backoff) raises the main screen's banner. */
    @Test fun aGenericUnauthorizedStillMarksThePairingInvalid() {
        for (name in calls.keys) {
            assertFalse(name, wiped(name, respond(401, """{"error":"device authentication failed"}""")))
            assertTrue(name, state.pairingInvalid)
        }
    }

    @Test fun theHandlerNeverSeesTheSecretsAndTheExceptionCarriesNone() {
        server.enqueue(respond(401, """{"error":"device_unknown"}"""))
        val e = runCatching { kotlinx.coroutines.runBlocking { api.pullJob() } }.exceptionOrNull()!!
        assertFalse((e.message ?: "").contains(secret)); assertEquals(listOf("dev"), gone)
    }
}
