package com.a42r.smsgateway.auth

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import java.io.File

/**
 * The phone sign-in contract vectors (spec §9 "Contract vectors"). The CONTRACT file `docs/test-vectors-phone-auth.json` is produced by
 * the server side (task S0). Until it exists, the Android fixture `src/test/resources/phone-auth-vectors-fixture.json` (generated
 * from the spec's description: AES-256-GCM doorbell with IV = HMAC(push_key, push_id)[:12], derived challenge_key, sorted compact JSON,
 * the signed string `POST|/api/v1/device/auth/<rid>/decision|<sha256>|<ts>`, a fixed P-256 key) is used.
 *
 * To repoint: when the contract file lands, [load] reads it instead; if its key names differ from the fixture's, change ONLY the
 * accessors below (every test reads through them).
 */
class PhoneAuthVectors(val root: JsonObject, val source: String) {
    private fun o(vararg path: String): JsonObject = path.fold(root) { acc, k -> acc[k]?.jsonObject ?: error("vector key '${path.joinToString(".")}' missing in $source: repoint PhoneAuthVectors") }
    private fun s(obj: JsonObject, k: String) = obj[k]?.jsonPrimitive?.content ?: error("vector key '$k' missing in $source: repoint PhoneAuthVectors")

    val pushKeyB64 get() = s(root, "push_key_b64")
    val now get() = root["now"]!!.jsonPrimitive.long
    val authP get() = s(o("auth"), "p")
    val authI get() = s(o("auth"), "i")
    val authPlaintext get() = s(o("auth"), "plaintext")
    val resolvedP get() = s(o("auth_resolved"), "p")
    val resolvedI get() = s(o("auth_resolved"), "i")
    val resolvedPlaintext get() = s(o("auth_resolved"), "plaintext")
    val decisionRid get() = s(o("decision"), "request_id")
    val decisionPath get() = s(o("decision"), "path")
    val decisionTs get() = s(o("decision"), "timestamp").toLong()
    val decidedTs get() = s(o("decision"), "decided_ts").toLong()
    val decisionBody get() = s(o("decision"), "body")
    val decisionSha get() = s(o("decision"), "body_sha256")
    val signedString get() = s(o("decision"), "signed_string")
    val publicKeyPem get() = s(o("decision"), "public_key_pem")
    val signatureB64 get() = s(o("decision"), "signature_b64")
    val denyNotMeBody get() = s(o("decision"), "deny_not_me_body")

    companion object {
        fun contractFile(): File? = listOf(File("../../docs/test-vectors-phone-auth.json"), File("../docs/test-vectors-phone-auth.json"), File("docs/test-vectors-phone-auth.json"))
            .firstOrNull { it.exists() }

        fun load(): PhoneAuthVectors {
            contractFile()?.let { return PhoneAuthVectors(Json.parseToJsonElement(it.readText()).jsonObject, it.path) }
            val text = PhoneAuthVectors::class.java.getResourceAsStream("/phone-auth-vectors-fixture.json")!!.readBytes().toString(Charsets.UTF_8)
            return PhoneAuthVectors(Json.parseToJsonElement(text).jsonObject, "phone-auth-vectors-fixture.json")
        }
    }
}
