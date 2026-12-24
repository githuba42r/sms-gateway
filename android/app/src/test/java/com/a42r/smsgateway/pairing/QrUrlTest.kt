package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** The short QR text `https://host[:port]/pair#code=CODE`. */
class QrUrlTest {
    private fun ok(s: String) = QrUrl.parse(s)!!

    @Test fun validUrlGivesServerAndCode() {
        val q = ok("https://sms.example.com/pair#code=ABCD2345")
        assertEquals("https://sms.example.com", ServerUrl.normalized(q.server)); assertEquals("ABCD2345", q.code)
    }

    @Test fun hostCaseDefaultPortWhitespaceAndLowerCaseCodeAreNormalised() {
        val q = ok("  HTTPS://SMS.Example.COM:443/pair#code=abcd2345 \n")
        assertEquals("https://sms.example.com", ServerUrl.normalized(q.server)); assertEquals("ABCD2345", q.code)
        assertEquals("https://sms.example.com:8443", ServerUrl.normalized(ok("https://sms.example.com:8443/pair#code=ABCD2345").server))
    }

    @Test fun jsonIsLeftToTheOldParserAndOtherTextIsRejected() {
        assertNull(QrUrl.parse("""{"v":1}""")); assertNull(QrUrl.parse("  {"))
        assertThrows(PairingFailure::class.java) { QrUrl.parse("hello") }
    }

    @Test fun rejections() {
        val bad = listOf(
            "http://sms.example.com/pair#code=ABCD2345",
            "javascript:alert(1)//pair#code=ABCD2345", "ftp://sms.example.com/pair#code=ABCD2345", "intent://sms.example.com/pair#code=ABCD2345",
            "https://u:p@sms.example.com/pair#code=ABCD2345", "https://u@sms.example.com/pair#code=ABCD2345",
            "https://sms.example.com/pair?x=1#code=ABCD2345", "https://sms.example.com/pair?#code=ABCD2345",
            "https://sms.example.com/pair/extra#code=ABCD2345", "https://sms.example.com/other#code=ABCD2345",
            "https://sms.example.com/#code=ABCD2345", "https://sms.example.com#code=ABCD2345", "https://sms.example.com/pair/#code=ABCD2345",
            "https://sms.example.com/pair", "https://sms.example.com/pair#", "https://sms.example.com/pair#code=",
            "https://sms.example.com/pair#code=ABCD234", "https://sms.example.com/pair#code=ABCD23456", "https://sms.example.com/pair#code=" + "A".repeat(5000),
            "https://sms.example.com/pair#code=ABCD2345&x=1", "https://sms.example.com/pair#x=1&code=ABCD2345", "https://sms.example.com/pair#code=ABCD2345&code=ABCD2345",
            "https://sms.example.com/pair#token=ABCD2345", "https://sms.example.com/pair#code=ABC D345", "https://sms.example.com/pair#code=ABCD-345",
            "https://sms.example.com/pair/../pair#code=ABCD2345", "https://sms.example.com/pair#code=ABCD2345#x",
        )
        for (s in bad) {
            val e = assertThrows(s, PairingFailure::class.java) { QrUrl.parse(s) }
            assertFalse("message must not leak the code: $s", e.message.orEmpty().contains("ABCD2345"))
        }
    }

    // ---- through the session: same bootstrap + confirm flow as host + code ----
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val boot = """{"v":1,"server_url":"https://sms.example.com","pk":"PEM","fcm":{"projectId":"proj-a","applicationId":"1:1:android:a","apiKey":"key-a","gcmSenderId":"1"}}"""
    private val api = FakeApi().apply { bootstrapBody = boot }
    private val store = FakeStore().apply { current = Pairing("old", "a", "b", "https://old.example", "pem", fcm) }
    private fun session() = PairingSession(PairingRepository(api, FakeSigner(), FirebaseBootstrap(FakeGateway()), store, FakeSims(), "n", "m", nowSeconds = { 1000 }), api, nowSeconds = { 1000 })

    @Test fun urlQrFetchesBootstrapAndPendsWithCodeAndNothingChanges() = runTest {
        val s = session()
        val p = s.prepareFromQrText("https://sms.example.com/pair#code=abcd2345")
        assertEquals(listOf("https://sms.example.com"), api.bootstrapCalls)
        assertEquals("sms.example.com", p.host); assertEquals("proj-a", p.projectId); assertEquals("ABCD2345", p.code); assertNull(p.payload.token)
        assertEquals("old", store.current?.deviceId); assertTrue(api.requests.isEmpty())
        assertTrue(s.confirm().isSuccess)
        assertEquals("ABCD2345", api.requests.single().second.code)
    }

    @Test fun advertisedServerMustMatchTheQrHost() = runTest {
        api.bootstrapBody = boot.replace("sms.example.com", "evil.example.com")
        val e = assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { session().prepareFromQrText("https://sms.example.com/pair#code=ABCD2345") } }
        assertEquals(PairingError.InvalidServerUrl, e.error)
    }

    @Test fun oldJsonQrStillWorksWithoutBootstrap() = runTest {
        val json = """{"v":1,"server_url":"https://sms.example.com","pk":"PEM","token":"tok123","expires":2000,"fcm":{"projectId":"proj-a","applicationId":"1:1:android:a","apiKey":"key-a","gcmSenderId":"1"}}"""
        val p = session().prepareFromQrText(json)
        assertEquals("tok123", p.payload.token); assertTrue(api.bootstrapCalls.isEmpty())
    }

    @Test fun badUrlQrCreatesNoPendingAndNoNetwork() = runTest {
        val s = session()
        assertThrows(PairingFailure::class.java) { kotlinx.coroutines.runBlocking { s.prepareFromQrText("http://sms.example.com/pair#code=ABCD2345") } }
        assertNull(s.pending); assertTrue(api.bootstrapCalls.isEmpty())
    }
}
