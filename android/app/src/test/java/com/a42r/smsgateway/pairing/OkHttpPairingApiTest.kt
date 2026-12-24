package com.a42r.smsgateway.pairing

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

class OkHttpPairingApiTest {
    private val server = MockWebServer()
    private val api = OkHttpPairingApi(allowInsecure = true)
    private val req = RegisterRequest("tok", null, "fcm", "PEM", "sig", "name", listOf(SimInfo(1, "+61", "L")), "model")
    private fun url() = server.url("").toString().trimEnd('/')
    @After fun down() = server.shutdown()

    private fun error(status: Int): PairingError {
        server.enqueue(MockResponse().setResponseCode(status).setBody("""{"error":"x"}"""))
        return assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.register(url(), req) } }.error
    }

    @Test fun successParsesAndSendsContract() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"smsgwd_a","push_key_b64":"AAAA"}"""))
        val r = api.register(url(), req)
        assertEquals(RegisterResponse("d", "smsgwd_a", "AAAA"), r)
        val rec = server.takeRequest()
        assertEquals("/api/v1/device/register", rec.path)
        assertEquals("POST", rec.method)
        val body = Json.parseToJsonElement(rec.body.readUtf8()).jsonObject
        assertEquals("tok", body["token"]!!.jsonPrimitive.content)
        assertEquals(false, body.containsKey("code"))
        assertEquals("fcm", body["fcm_token"]!!.jsonPrimitive.content)
        assertEquals("PEM", body["device_pubkey"]!!.jsonPrimitive.content)
        assertEquals(1, body["sims"]!!.jsonArray.size)
        assertEquals(1, body["sims"]!!.jsonArray[0].jsonObject["subscription_id"]!!.jsonPrimitive.content.toInt())
        assertEquals("+61", body["sims"]!!.jsonArray[0].jsonObject["number"]!!.jsonPrimitive.content)
        assertEquals("L", body["sims"]!!.jsonArray[0].jsonObject["label"]!!.jsonPrimitive.content)
        assertEquals("sig", body["signature"]!!.jsonPrimitive.content)
        assertEquals("name", body["name"]!!.jsonPrimitive.content)
        assertEquals("model", body["model"]!!.jsonPrimitive.content)
        assertEquals("application/json", rec.getHeader("Content-Type")!!.substringBefore(";"))
    }

    @Test fun maps410() = assertEquals(PairingError.CodeUsedOrExpired, error(410))
    @Test fun maps404() = assertEquals(PairingError.UnknownCode, error(404))
    @Test fun maps400() = assertEquals(PairingError.BadSignature, error(400))
    @Test fun maps500() = assertEquals(PairingError.Server, error(500))

    @Test fun networkFailureMapped() {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START))
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.register(url(), req) } }
        assertEquals(PairingError.Network, e.error)
    }

    @Test fun maps429WithRetryAfter() {
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "42").setBody("{}"))
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.register(url(), req) } }
        assertEquals(PairingError.RateLimited, e.error); assertEquals(42, e.retryAfterS)
    }

    @Test fun redirectIsNotFollowed() {
        val other = MockWebServer().apply { start() }
        try {
            server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", other.url("/evil").toString()))
            val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.register(url(), req) } }
            assertEquals(PairingError.Server, e.error)
            assertEquals(0, other.requestCount)
        } finally { other.shutdown() }
    }

    @Test fun httpServerUrlRejectedUnlessTestFlag() {
        val strict = OkHttpPairingApi()
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { strict.register("http://sms.example.com", req) } }
        assertEquals(PairingError.InvalidServerUrl, e.error); assertEquals(0, server.requestCount)
    }

    @Test fun bootstrapIsAnUnauthenticatedGetAndReturnsBody() = runTest {
        server.enqueue(MockResponse().setBody("""{"v":1}"""))
        assertEquals("""{"v":1}""", api.bootstrap(url()))
        val r = server.takeRequest()
        assertEquals("GET", r.method); assertEquals("/api/v1/device/bootstrap", r.path); assertEquals(null, r.getHeader("Authorization"))
    }

    @Test fun bootstrap429And503AndRedirect() {
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "7"))
        assertEquals(PairingError.RateLimited, assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.bootstrap(url()) } }.error)
        server.enqueue(MockResponse().setResponseCode(503).setBody("""{"error":"not_ready"}"""))
        assertEquals(PairingError.Server, assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.bootstrap(url()) } }.error)
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", "http://evil.example/"))
        assertEquals(PairingError.Server, assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.bootstrap(url()) } }.error)
    }

    @Test fun bootstrapOversizedBodyRejected() {
        server.enqueue(MockResponse().setChunkedBody("x".repeat(200_000), 4096))
        assertEquals(PairingError.Server, assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { api.bootstrap(url()) } }.error)
    }
}
