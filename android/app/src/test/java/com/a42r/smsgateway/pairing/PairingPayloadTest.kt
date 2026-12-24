package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.fcm.FcmOptions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class PairingPayloadTest {
    private val now = 1_000L
    private val base = """{"v":1,"server_url":"https://sms.example.com","pk":"-----BEGIN PUBLIC KEY-----\nAAA\n-----END PUBLIC KEY-----\n","token":"tok123","expires":2000}"""
    private val withFcm = base.dropLast(1) +
        ""","fcm":{"projectId":"p","applicationId":"1:2:android:3","apiKey":"k","gcmSenderId":"2"}}"""

    @Test fun validWithoutFcm() {
        val p = PairingPayload.parse(base, now)
        assertEquals("https://sms.example.com", p.serverUrl)
        assertEquals("tok123", p.token)
        assertEquals(2000L, p.expires)
        assertEquals("-----BEGIN PUBLIC KEY-----\nAAA\n-----END PUBLIC KEY-----\n", p.serverPublicKeyPem)
        assertNull(p.fcm)
    }

    @Test fun validWithFcm() {
        val p = PairingPayload.parse(withFcm, now)
        assertEquals(FcmOptions("p", "1:2:android:3", "k", "2"), p.fcm)
    }

    @Test fun trailingSlashRemoved() {
        val p = PairingPayload.parse(base.replace("example.com\"", "example.com/\""), now)
        assertEquals("https://sms.example.com", p.serverUrl)
    }

    private fun errorOf(json: String): PairingError =
        assertThrows(PairingFailure::class.java) { PairingPayload.parse(json, now) }.error

    @Test fun missingPkRejected() {
        assertEquals(PairingError.InvalidPayload, errorOf(base.replace(Regex(""""pk":".*?","token""""), """"token"""")))
    }

    @Test fun missingTokenRejected() = assertEquals(PairingError.InvalidPayload, errorOf(base.replace(""""token":"tok123",""", "")))

    @Test fun expiredRejected() = assertEquals(PairingError.Expired, errorOf(base.replace("2000", "999")))

    @Test fun notJsonRejected() = assertEquals(PairingError.InvalidPayload, errorOf("hello"))

    @Test fun unsupportedVersionRejected() = assertEquals(PairingError.InvalidPayload, errorOf(base.replace(""""v":1""", """"v":2""")))

    private fun withUrl(u: String) = base.replace("https://sms.example.com", u)
    private fun urlError(u: String) = errorOf(withUrl(u))

    @Test fun cleartextServerRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("http://sms.example.com"))
    @Test fun userinfoRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://evil.com@sms.example.com"))
    @Test fun userinfoWithPasswordRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://u:p@sms.example.com"))
    @Test fun queryRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://sms.example.com?x=1"))
    @Test fun fragmentRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://sms.example.com/#x"))
    @Test fun dotDotRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://sms.example.com/../x"))
    @Test fun subPathRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://sms.example.com/sms"))
    @Test fun emptyHostRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https:///"))
    @Test fun malformedRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("https://exa mple.com"))
    @Test fun otherSchemeRejected() = assertEquals(PairingError.InvalidServerUrl, urlError("ftp://sms.example.com"))
    @Test fun portAllowedAndHostLowercased() {
        assertEquals("https://sms.example.com:8443", PairingPayload.parse(withUrl("https://SMS.Example.com:8443/"), now).serverUrl)
    }
    @Test fun idnHostIsPunycode() {
        val p = PairingPayload.parse(withUrl("https://b\u00fccher.example"), now)
        assertEquals("https://xn--bcher-kva.example", p.serverUrl)
        assertEquals("xn--bcher-kva.example", ServerUrl.hostLabel(p.serverUrl))
    }
    @Test fun hostLabelShowsNonDefaultPort() = assertEquals("sms.example.com:8443", ServerUrl.hostLabel("https://sms.example.com:8443"))

    @Test fun incompleteFcmBlockRejected() =
        assertEquals(PairingError.InvalidPayload, errorOf(base.dropLast(1) + ""","fcm":{"projectId":"p"}}"""))
}
