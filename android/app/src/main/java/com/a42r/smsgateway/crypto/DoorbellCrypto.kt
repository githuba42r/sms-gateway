package com.a42r.smsgateway.crypto

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.security.MessageDigest
import java.util.Base64
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

data class Doorbell(val v: Int, val type: String, val serverUrl: String, val pushId: String, val challengeKey: String)

/** [reason] is a stable machine code; the message never contains key material or payload. */
class DoorbellException(val reason: String) : Exception(reason)

/**
 * Server format (smsgw/crypto/doorbell.py, docs/test-vectors.json): AES-256-GCM, no AAD, IV = HMAC-SHA256(push_key, push_id)[:12],
 * plaintext = 2-byte BE length || compact JSON || zero padding, 512 bytes total; p = b64(ct||tag), i = b64(iv).
 */
object DoorbellCrypto {
    private const val PAD = 512
    /** `auth` / `auth_resolved`: phone-approved sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §3.5). */
    /** `notice` (Task 74b): an information notice for the user (kind `number_conflict`), see notice/AccountNotice.kt. */
    private val TYPES = setOf("send", "sync", "ping", "unpair", "contacts", "contacts_apply", "auth", "auth_resolved", "notice")

    fun open(pushKey: ByteArray, p: String, i: String): Doorbell = openWithFields(pushKey, p, i).first

    /** Like [open], plus the whole decrypted JSON object (the `auth` ring carries more fields than the common ones). */
    fun openWithFields(pushKey: ByteArray, p: String, i: String): Pair<Doorbell, JsonObject> {
        if (pushKey.size != 32) throw DoorbellException("bad_key")
        val ct = b64(p); val iv = b64(i)
        if (iv.size != 12) throw DoorbellException("bad_iv")
        val plain = try {
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, SecretKeySpec(pushKey, "AES"), GCMParameterSpec(128, iv)); doFinal(ct)
            }
        } catch (e: AEADBadTagException) { throw DoorbellException("bad_ciphertext") }
        catch (e: java.security.GeneralSecurityException) { throw DoorbellException("bad_ciphertext") }
        if (plain.size != PAD) throw DoorbellException("bad_length")
        val n = ((plain[0].toInt() and 0xff) shl 8) or (plain[1].toInt() and 0xff)
        if (n > PAD - 2) throw DoorbellException("bad_length")
        for (k in 2 + n until PAD) if (plain[k].toInt() != 0) throw DoorbellException("bad_padding")
        val o: JsonObject = try { Json.parseToJsonElement(String(plain, 2, n, Charsets.UTF_8)).jsonObject } catch (e: Exception) { throw DoorbellException("bad_json") }
        val v = try { o["v"]!!.jsonPrimitive.int } catch (e: Exception) { throw DoorbellException("bad_json") }
        if (v != 1) throw DoorbellException("unknown_version")
        fun s(k: String): String = try { o[k]!!.jsonPrimitive.also { check(it.isString) }.content } catch (e: Exception) { throw DoorbellException("bad_json") }
        val type = s("type")
        if (type !in TYPES) throw DoorbellException("unknown_type")
        val pushId = s("push_id")
        val expectedIv = Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(pushKey, "HmacSHA256")); doFinal(pushId.toByteArray()) }.copyOf(12)
        if (!MessageDigest.isEqual(expectedIv, iv)) throw DoorbellException("iv_mismatch")
        return Doorbell(v, type, s("server_url"), pushId, s("challenge_key")) to o
    }

    private fun b64(s: String): ByteArray = try { Base64.getDecoder().decode(s) } catch (e: IllegalArgumentException) { throw DoorbellException("bad_base64") }
}
