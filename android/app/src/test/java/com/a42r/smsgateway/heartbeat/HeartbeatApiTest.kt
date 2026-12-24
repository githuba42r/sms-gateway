package com.a42r.smsgateway.heartbeat

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.pairing.SimInfo
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class HeartbeatApiTest {
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi
    private val payload = HeartbeatPayload(73, "wifi", "0.1.1-rc.12", true, 3600, listOf(SimInfo(3, "+61400000001", "Telco A")))

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true)
    }
    @After fun down() { runCatching { server.shutdown() } }

    @Test fun sendsSignedPostWithTypedFields() = runTest {
        server.enqueue(MockResponse().setBody("""{"server_time":1800000000,"interval_s":3600}"""))
        assertEquals(HeartbeatOutcome.Ok(1_800_000_000L, 3600), api.heartbeat(payload))
        val r = server.takeRequest()
        assertEquals("POST", r.method); assertEquals("/api/v1/device/heartbeat", r.path)
        assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization"))
        val raw = r.body.readByteArray()
        val j = Json.parseToJsonElement(String(raw)).jsonObject
        assertEquals(73, j["battery"]!!.jsonPrimitive.int); assertFalse(j["battery"]!!.jsonPrimitive.isString)
        assertEquals("wifi", j["network"]!!.jsonPrimitive.content)
        assertEquals("0.1.1-rc.12", j["app_version"]!!.jsonPrimitive.content)
        assertTrue(j["unrestricted_battery"]!!.jsonPrimitive.boolean)
        assertEquals(3600, j["interval_s"]!!.jsonPrimitive.int)
        assertTrue(j["interval_s"]!!.jsonPrimitive.int in 60..86400 && j["battery"]!!.jsonPrimitive.int in 0..100)
        val sim = j["sims"]!!.jsonArray.single().jsonObject
        assertEquals(3, sim["subscription_id"]!!.jsonPrimitive.int); assertEquals("+61400000001", sim["number"]!!.jsonPrimitive.content)
        assertEquals("Telco A", sim["label"]!!.jsonPrimitive.content)
        assertFalse(j.containsKey("charging"))                                          // the server has no such field
        val msg = DeviceAuthHeaders.message("POST", "/api/v1/device/heartbeat", raw, now)
        assertEquals(now.toString(), r.getHeader("X-Device-Timestamp"))
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun omittedSimsAndBatteryAreAbsentNotNull() = runTest {
        server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(payload.copy(sims = null, battery = null))
        val j = Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject
        assertFalse(j.containsKey("sims")); assertFalse(j.containsKey("battery"))
    }

    @Test fun emptySimListIsSentAsEmptyArray() = runTest {
        server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(payload.copy(sims = emptyList()))
        assertEquals(0, Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject["sims"]!!.jsonArray.size)
    }

    @Test fun nullSimLabelIsSentAsJsonNull() = runTest {
        server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(payload.copy(sims = listOf(SimInfo(1, "", null))))
        val sim = Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject["sims"]!!.jsonArray.single().jsonObject
        assertEquals(JsonNull, sim["label"]); assertEquals(JsonPrimitive(""), sim["number"])
    }

    @Test fun unauthorizedFlagsThePairingAndA2xxClearsIt() = runTest {
        server.enqueue(MockResponse().setResponseCode(401))
        try { api.heartbeat(payload); org.junit.Assert.fail() } catch (e: PairingInvalidException) {}
        assertTrue(state.pairingInvalid)
        server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(payload); assertFalse(state.pairingInvalid)
    }

    @Test fun rateLimitCarriesRetryAfter() = runTest {
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "90"))
        assertEquals(HeartbeatOutcome.RateLimited(90), api.heartbeat(payload))
        server.enqueue(MockResponse().setResponseCode(429))
        assertEquals(HeartbeatOutcome.RateLimited(null), api.heartbeat(payload))
    }

    @Test fun serverErrorsRetryAndClientErrorsAreRejected() = runTest {
        server.enqueue(MockResponse().setResponseCode(503)); assertEquals(HeartbeatOutcome.RetryLater(503), api.heartbeat(payload))
        server.enqueue(MockResponse().setResponseCode(400)); assertEquals(HeartbeatOutcome.Rejected(400), api.heartbeat(payload))
    }

    @Test fun unreachableServerIsRetryLaterWithNoStatus() = runTest {
        server.shutdown()
        assertEquals(HeartbeatOutcome.RetryLater(null), api.heartbeat(payload))
    }

    @Test fun unparsableSuccessBodyIsStillOk() = runTest {
        server.enqueue(MockResponse().setBody("not json"))
        assertEquals(HeartbeatOutcome.Ok(null, null), api.heartbeat(payload))
    }

    /** Task 51 M15: the clock offset is taken from a 401's Date header (any signed call), so Ping and verify can judge the clock. */
    @Test fun aGenericUnauthorizedReportsTheServerClockFromItsDateHeader() = runTest {
        val skews = mutableListOf<Long>()
        val a = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, onServerClock = { skews += it })
        val date = java.time.format.DateTimeFormatter.RFC_1123_DATE_TIME.format(
            java.time.ZonedDateTime.ofInstant(java.time.Instant.ofEpochSecond(now + 600), java.time.ZoneOffset.UTC))     // the server is 10 minutes ahead
        server.enqueue(MockResponse().setResponseCode(401).setHeader("Date", date).setBody("""{"error":"device authentication failed"}"""))
        runCatching { a.heartbeat(payload) }
        assertEquals(listOf(600_000L), skews)
    }

    /** Task 51 M11: a 2xx heartbeat body is read with a cap: a huge body is ignored (still a success), never read into memory. */
    @Test fun aHugeSuccessBodyIsIgnoredButStillASuccess() = runTest {
        server.enqueue(MockResponse().setBody("""{"server_time":1800000000,"account":{"display":"a***@x"},"pad":"""" + "x".repeat(200_000) + "\"}"))
        assertEquals(HeartbeatOutcome.Ok(null, null), api.heartbeat(payload))
        assertNull(store.current!!.accountDisplay)
    }
}
