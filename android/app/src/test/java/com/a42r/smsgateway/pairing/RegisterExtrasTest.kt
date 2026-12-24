package com.a42r.smsgateway.pairing

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 47: hardware_id in the register request, repaired and account.display in the reply. */
class RegisterExtrasTest {
    private val server = MockWebServer()
    private val api = OkHttpPairingApi(allowInsecure = true)
    private val hw = "a".repeat(64)
    private fun req(h: String? = hw) = RegisterRequest("tok", null, "fcm", "PEM", "sig", "name", emptyList(), "model", hardwareId = h)
    private fun url() = server.url("").toString().trimEnd('/')
    @After fun down() = server.shutdown()

    @Test fun sendsHardwareIdWhenPresentAndOmitsItOtherwise() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"a","push_key_b64":"AAAA"}"""))
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"a","push_key_b64":"AAAA"}"""))
        api.register(url(), req()); api.register(url(), req(null))
        assertEquals(hw, Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject["hardware_id"]!!.jsonPrimitive.content)
        assertFalse(Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject.containsKey("hardware_id"))
    }

    @Test fun parsesRepairedAndAccountDisplay() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody(
            """{"device_id":"d","device_auth":"a","push_key_b64":"AAAA","repaired":true,"account":{"display":"ph…@aspedia.net"}}"""))
        val r = api.register(url(), req())
        assertTrue(r.repaired); assertEquals("ph…@aspedia.net", r.accountDisplay)
    }

    @Test fun absentOrOddFieldsMeanNotRepairedAndNoAccount() = runTest {
        for (extra in listOf("", ""","repaired":"yes","account":"x"""", ""","account":{"display":""}""", ""","account":{"display":123}""", ""","account":null""")) {
            server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"a","push_key_b64":"AAAA"$extra}"""))
            val r = api.register(url(), req())
            assertFalse(extra, r.repaired); assertNull(extra, r.accountDisplay)
        }
    }

    @Test fun accountDisplayIsCleanedAndBounded() {
        assertEquals("ph…@x.org", AccountDisplay.clean("  ph…@x.org \n"))
        assertEquals("ab", AccountDisplay.clean("a\u0000\u0007b"))
        assertNull(AccountDisplay.clean("x".repeat(500)))
        assertNull(AccountDisplay.clean(null)); assertNull(AccountDisplay.clean("   "))
    }
}
