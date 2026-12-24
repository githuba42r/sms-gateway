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
    private val api = OkHttpPairingApi()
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
}
