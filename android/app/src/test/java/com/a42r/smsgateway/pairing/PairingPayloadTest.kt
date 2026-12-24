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

    @Test fun cleartextServerRejected() =
        assertEquals(PairingError.InvalidPayload, errorOf(base.replace("https://", "http://")))

    @Test fun incompleteFcmBlockRejected() =
        assertEquals(PairingError.InvalidPayload, errorOf(base.dropLast(1) + ""","fcm":{"projectId":"p"}}"""))
}
