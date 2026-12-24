package com.a42r.smsgateway.device

import com.a42r.smsgateway.pairing.FakeSigner
import org.junit.Assert.assertEquals
import org.junit.Test

class DeviceAuthHeadersTest {
    @Test fun signsMethodPathBodyHashAndTimestamp() {
        val signer = FakeSigner()
        val h = DeviceAuthHeaders.build("smsgwd_abc", signer, "post", "/api/v1/device/heartbeat?x=1", "{}".toByteArray(), 1700000000)
        val emptyBodyOfBraces = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
        assertEquals("Bearer smsgwd_abc", h["Authorization"])
        assertEquals("1700000000", h["X-Device-Timestamp"])
        assertEquals(listOf("POST|/api/v1/device/heartbeat?x=1|$emptyBodyOfBraces|1700000000"), signer.signed)
    }

    @Test fun pemWrapsSpkiAt64Columns() {
        val pem = Pem.publicKey(ByteArray(100) { it.toByte() })
        assertEquals("-----BEGIN PUBLIC KEY-----", pem.lines().first())
        assertEquals("-----END PUBLIC KEY-----", pem.trimEnd().lines().last())
        assertEquals(true, pem.lines().drop(1).dropLast(2).all { it.length <= 64 })
    }
}
