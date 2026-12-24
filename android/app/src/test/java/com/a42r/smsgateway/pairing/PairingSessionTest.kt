package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingSessionTest {
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val qr = """{"v":1,"server_url":"https://sms.example.com","pk":"PEM","token":"tok123","expires":2000,""" +
        """"fcm":{"projectId":"proj-a","applicationId":"1:1:android:a","apiKey":"key-a","gcmSenderId":"1"}}"""
    private val api = FakeApi()
    private val signer = FakeSigner()
    private val gateway = FakeGateway()
    private val store = FakeStore().apply { current = Pairing("old", "a", "b", "https://old.example", "pem", fcm) }
    private fun repo(default: FcmOptions? = null) = PairingRepository(
        api, signer, FirebaseBootstrap(gateway), store, FakeSims(), "n", "m", nowSeconds = { 1000 }, defaultFcm = default)
    private fun session(default: FcmOptions? = null) = PairingSession(repo(default), api, nowSeconds = { 1000 })

    @Test fun scanOnlyPreparesAndTouchesNothing() {
        val s = session()
        val p = s.prepareFromQr(qr)
        assertEquals("sms.example.com", p.host); assertEquals("proj-a", p.projectId)
        assertEquals("old", store.current?.deviceId)           // old pairing intact
        assertTrue(signer.log.isEmpty()); assertTrue(gateway.log.isEmpty()); assertTrue(api.requests.isEmpty())
    }

    @Test fun cancelLeavesEverythingUntouched() = runTest {
        val s = session(); s.prepareFromQr(qr); s.cancel()
        assertNull(s.pending)
        assertEquals("old", store.current?.deviceId)
        assertTrue(signer.log.isEmpty()); assertTrue(api.requests.isEmpty())
        assertThrows(IllegalStateException::class.java) { kotlinx.coroutines.runBlocking { s.confirm() } }
    }

    @Test fun confirmPairsAndClearsPending() = runTest {
        val s = session(); s.prepareFromQr(qr)
        val r = s.confirm()
        assertTrue(r.isSuccess); assertEquals("dev1", store.current?.deviceId); assertNull(s.pending)
    }

    @Test fun invalidQrDoesNotCreatePending() {
        val s = session()
        assertThrows(PairingFailure::class.java) { s.prepareFromQr("hello") }
        assertNull(s.pending)
    }

    @Test fun missingFcmWithoutDefaultFails() {
        val e = assertThrows(PairingFailure::class.java) { session().prepareFromQr(qr.replace(Regex(",\"fcm\":\\{.*\\}\\}"), "}")) }
        assertEquals(PairingError.NoFcmOptions, e.error)
    }

    @Test fun missingFcmUsesBuildDefault() {
        val d = FcmOptions("default-proj", "1:9:android:d", "kd", "9")
        val p = session(d).prepareFromQr(qr.replace(Regex(",\"fcm\":\\{.*\\}\\}"), "}"))
        assertEquals("default-proj", p.projectId)
    }

    @Test fun payloadFcmOverridesBuildDefault() {
        val d = FcmOptions("default-proj", "1:9:android:d", "kd", "9")
        assertEquals("proj-a", session(d).prepareFromQr(qr).projectId)
    }

    // ---- manual host + code ----
    private fun boot(host: String = "sms.example.com", extra: String = "") =
        """{"v":1,"server_url":"https://$host","pk":"PEM","fcm":{"projectId":"proj-a","applicationId":"1:1:android:a","apiKey":"key-a","gcmSenderId":"1"}$extra}"""

    @Test fun manualFetchesBootstrapOverTlsHostAndPreparesWithCode() = runTest {
        api.bootstrapBody = boot()
        val s = session(); val p = s.prepareFromHostAndCode(" SMS.example.com ", "abcd2345")
        assertEquals(listOf("https://sms.example.com"), api.bootstrapCalls)
        assertEquals("ABCD2345", p.code); assertEquals("sms.example.com", p.host); assertEquals("proj-a", p.projectId)
        assertEquals("old", store.current?.deviceId)
        assertTrue(signer.log.isEmpty())
        s.confirm()
        assertEquals("ABCD2345", api.requests.single().second.code); assertNull(api.requests.single().second.token)
    }

    @Test fun manualRejectsBadHostInputsWithoutNetwork() = runTest {
        for (h in listOf("", "user@sms.example.com", "sms .example.com", "a\\b", "http://sms.example.com", "ftp://sms.example.com", "https://",
                "https://user@sms.example.com/", "https://user:pw@sms.example.com", "https://sms.example.com\\@evil.example", "sms.example.com@evil.example/x")) {
            val e = assertThrows(h, PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode(h, "ABCD2345") } }
            assertEquals(h, PairingError.InvalidServerUrl, e.error)
        }
        assertTrue(api.bootstrapCalls.isEmpty())
    }

    @Test fun manualRejectsBadCode() = runTest {
        for (c in listOf("", "ABC", "ABCD23456", "ABCD-234")) {
            val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("sms.example.com", c) } }
            assertEquals(PairingError.InvalidPayload, e.error)
        }
        assertTrue(api.bootstrapCalls.isEmpty())
    }

    @Test fun manualRejectsServerAdvertisingAnotherHost() = runTest {
        api.bootstrapBody = boot(host = "evil.example.com")
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("sms.example.com", "ABCD2345") } }
        assertEquals(PairingError.InvalidServerUrl, e.error)
    }

    @Test fun manualAcceptsPortInHostInput() = runTest {
        api.bootstrapBody = boot(host = "sms.example.com:8443")
        val p = session().prepareFromHostAndCode("sms.example.com:8443", "ABCD2345")
        assertEquals("sms.example.com:8443", p.host)
    }

    @Test fun manualBootstrapRateLimitedPropagates() = runTest {
        api.bootstrapError = PairingFailure(PairingError.RateLimited, "slow down", retryAfterS = 120)
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("sms.example.com", "ABCD2345") } }
        assertEquals(PairingError.RateLimited, e.error); assertEquals(120, e.retryAfterS)
    }

    @Test fun bootstrapWithoutFcmAndNoDefaultFails() = runTest {
        api.bootstrapBody = """{"v":1,"server_url":"https://sms.example.com","pk":"PEM"}"""
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("sms.example.com", "ABCD2345") } }
        assertEquals(PairingError.NoFcmOptions, e.error)
    }

    // ---- Task 51 U1: a pasted full URL ----

    @Test fun manualAcceptsAPastedHttpsUrlWithPathQueryOrFragment() = runTest {
        for (h in listOf("https://sms.example.com", "https://sms.example.com/", " HTTPS://SMS.example.com/pair#code=ABCD2345 ",
                "https://sms.example.com/devices?x=1", "sms.example.com/pair", "https://sms.example.com#f")) {
            api.bootstrapBody = boot(); api.bootstrapCalls.clear()
            val p = session().prepareFromHostAndCode(h, "ABCD2345")
            assertEquals(h, listOf("https://sms.example.com"), api.bootstrapCalls)
            assertEquals(h, "sms.example.com", p.host)
        }
    }

    @Test fun aPastedUrlWithAPortKeepsThePort() = runTest {
        api.bootstrapBody = boot(host = "sms.example.com:8443")
        val p = session().prepareFromHostAndCode("https://sms.example.com:8443/pair", "ABCD2345")
        assertEquals("sms.example.com:8443", p.host); assertEquals(listOf("https://sms.example.com:8443"), api.bootstrapCalls)
    }

    @Test fun aPastedHttpUrlIsRefusedWithAClearMessageAndNoNetwork() = runTest {
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("http://sms.example.com/", "ABCD2345") } }
        assertEquals(PairingError.InvalidServerUrl, e.error); assertTrue(e.message!!, e.message!!.contains("https"))
        assertTrue(api.bootstrapCalls.isEmpty())
    }

    @Test fun aPastedUrlStillHasToMatchTheAdvertisedServer() = runTest {
        api.bootstrapBody = boot(host = "evil.example.com")
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromHostAndCode("https://sms.example.com/pair", "ABCD2345") } }
        assertEquals(PairingError.InvalidServerUrl, e.error)
    }

    @Test fun anIdnInAPastedUrlIsShownAsPunycodeInTheConfirmDialog() = runTest {
        api.bootstrapBody = boot(host = "xn--bcher-kva.example")
        val p = session().prepareFromHostAndCode("https://bücher.example/pair", "ABCD2345")
        assertEquals("xn--bcher-kva.example", p.host)
    }
}
