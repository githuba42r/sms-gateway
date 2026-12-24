package com.a42r.smsgateway.device

import java.security.MessageDigest

/**
 * Headers for device -> server calls (server: smsgw/deviceauth.py).
 * Signed message: METHOD|path[?query]|sha256hex(body)|timestamp.
 */
object DeviceAuthHeaders {
    fun message(method: String, pathAndQuery: String, body: ByteArray, timestamp: Long): String =
        "${method.uppercase()}|$pathAndQuery|${sha256Hex(body)}|$timestamp"

    fun build(deviceAuth: String, signer: DeviceSigner, method: String, pathAndQuery: String,
              body: ByteArray, nowSeconds: Long): Map<String, String> = mapOf(
        "Authorization" to "Bearer $deviceAuth",
        "X-Device-Timestamp" to nowSeconds.toString(),
        "X-Device-Signature" to signer.sign(message(method, pathAndQuery, body, nowSeconds).toByteArray()),
    )

    fun sha256Hex(b: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
}
