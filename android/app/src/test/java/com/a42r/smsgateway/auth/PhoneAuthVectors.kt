package com.a42r.smsgateway.auth

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import java.io.File

/**
 * The phone sign-in contract vectors (spec §9 "Contract vectors"): the SERVER-generated file `docs/test-vectors-phone-auth.json`
 * (server/tests/crypto/vectors_phone_auth.py builds it from the real server code and server/tests/crypto/test_phone_auth_vectors.py
 * checks it). The sealed `auth` / `auth_resolved` doorbells, the decision body / signed string / fixed P-256 signature, and the
 * `contract` section (exact wire shapes, replayed against the real app by server/tests/phoneauth/test_contract.py) are all read from
 * it, so the phone is tested against the bytes the server produces. Every test reads through the accessors below.
 */
class PhoneAuthVectors(val root: JsonObject, val source: String) {
    private fun s(obj: JsonObject, k: String) = obj[k]?.jsonPrimitive?.content ?: error("vector key '$k' missing in $source")
    private fun bell(i: Int): JsonObject = root["doorbell"]!!.jsonArray[i].jsonObject
    private val decision: JsonObject get() = root["decision"]!!.jsonObject

    val pushKeyB64 get() = s(bell(0), "push_key_b64")
    /** The request time of the `auth` ring: the clock the ring is checked at. */
    val now get() = bell(0)["payload"]!!.jsonObject["ts"]!!.jsonPrimitive.long
    val authP get() = s(bell(0)["expected"]!!.jsonObject, "p")
    val authI get() = s(bell(0)["expected"]!!.jsonObject, "i")
    val authPlaintext get() = bell(0)["payload"]!!.jsonObject.toString()
    val resolvedP get() = s(bell(1)["expected"]!!.jsonObject, "p")
    val resolvedI get() = s(bell(1)["expected"]!!.jsonObject, "i")
    val resolvedPlaintext get() = bell(1)["payload"]!!.jsonObject.toString()
    val decisionPath get() = s(decision, "path")
    val decisionRid get() = decisionPath.removePrefix("/api/v1/device/auth/").removeSuffix("/decision")
    val decisionTs get() = s(decision, "timestamp").toLong()
    val decisionBody get() = s(decision, "body")
    val decidedTs get() = Json.parseToJsonElement(decisionBody).jsonObject["decided_ts"]!!.jsonPrimitive.long
    val decisionSha get() = s(decision, "body_sha256_hex")
    val signedString get() = s(decision, "signed_string")
    val publicKeyPem get() = s(decision, "device_public_key_pem")
    val signatureB64 get() = s(decision, "signature_b64")
    val denyNotMeBody get() = s(decision, "deny_example_body")
    /** The shared wire contract (`contract` section). */
    val contract: JsonObject get() = root["contract"]!!.jsonObject

    companion object {
        fun contractFile(): File = listOf(File("../../docs/test-vectors-phone-auth.json"), File("../docs/test-vectors-phone-auth.json"), File("docs/test-vectors-phone-auth.json"))
            .firstOrNull { it.exists() } ?: error("docs/test-vectors-phone-auth.json not found (run the tests from the repository)")

        fun load(): PhoneAuthVectors = contractFile().let { PhoneAuthVectors(Json.parseToJsonElement(it.readText()).jsonObject, it.path) }
    }
}
