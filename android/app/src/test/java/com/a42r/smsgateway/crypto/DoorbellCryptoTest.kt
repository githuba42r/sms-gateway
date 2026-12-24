package com.a42r.smsgateway.crypto

import com.a42r.smsgateway.DoorbellSealer
import com.a42r.smsgateway.vectorsFile
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.util.Base64

class DoorbellCryptoTest {
    private val key = ByteArray(32) { it.toByte() }

    private fun rejects(reason: String, p: String, i: String, k: ByteArray = key) {
        try { DoorbellCrypto.open(k, p, i); fail("expected rejection $reason") }
        catch (e: DoorbellException) { assertEquals(reason, e.reason) }
    }

    @Test fun sharedServerVectorsOpen() {
        val vectors = Json.parseToJsonElement(vectorsFile().readText()).jsonObject["doorbell"]!!.jsonArray
        assertTrue(vectors.isNotEmpty())
        for (v in vectors) {
            val o = v.jsonObject
            val d = DoorbellCrypto.open(
                Base64.getDecoder().decode(o["push_key_b64"]!!.jsonPrimitive.content),
                o["expected"]!!.jsonObject["p"]!!.jsonPrimitive.content, o["expected"]!!.jsonObject["i"]!!.jsonPrimitive.content)
            val pl = o["payload"]!!.jsonObject
            assertEquals(pl["push_id"]!!.jsonPrimitive.content, d.pushId)
            assertEquals(pl["server_url"]!!.jsonPrimitive.content, d.serverUrl)
            assertEquals(pl["type"]!!.jsonPrimitive.content, d.type)
            assertEquals(pl["challenge_key"]!!.jsonPrimitive.content, d.challengeKey)
            assertEquals(1, d.v)
        }
    }

    @Test fun ownSealRoundTripsAllTypes() {
        for (t in listOf("send", "sync", "ping")) {
            val m = DoorbellSealer.doorbell(key, DoorbellSealer.json(type = t, pushId = "id-$t"))
            assertEquals(t, DoorbellCrypto.open(key, m["p"]!!, m["i"]!!).type)
        }
    }

    @Test fun wrongKeyFailsGcmTag() {
        val m = DoorbellSealer.doorbell(key, DoorbellSealer.json())
        rejects("bad_ciphertext", m["p"]!!, m["i"]!!, ByteArray(32) { 9 })
    }

    @Test fun badBase64() {
        val m = DoorbellSealer.doorbell(key, DoorbellSealer.json())
        rejects("bad_base64", "not base64!!", m["i"]!!)
        rejects("bad_base64", m["p"]!!, "@@@@")
    }

    @Test fun ivMustBe12Bytes() {
        val plain = DoorbellSealer.plain(DoorbellSealer.json())
        val (p, i) = DoorbellSealer.seal(key, ByteArray(16) { 1 }, plain)
        rejects("bad_iv", p, i)
    }

    @Test fun ivMustMatchPushId() {
        val (p, i) = DoorbellSealer.seal(key, ByteArray(12) { 1 }, DoorbellSealer.plain(DoorbellSealer.json()))
        rejects("iv_mismatch", p, i)
    }

    @Test fun lengthPrefixTooLarge() {
        val j = DoorbellSealer.json()
        val (p, i) = DoorbellSealer.seal(key, DoorbellSealer.iv(key, "push-1"), DoorbellSealer.plain(j, lengthPrefix = 511))
        rejects("bad_length", p, i)
    }

    @Test fun nonZeroPaddingRejected() {
        val j = DoorbellSealer.json()
        val (p, i) = DoorbellSealer.seal(key, DoorbellSealer.iv(key, "push-1"), DoorbellSealer.plain(j) { this[511] = 1 })
        rejects("bad_padding", p, i)
    }

    @Test fun wrongPlaintextSizeRejected() {
        val (p, i) = DoorbellSealer.seal(key, DoorbellSealer.iv(key, "push-1"), DoorbellSealer.plain(DoorbellSealer.json()).copyOf(256))
        rejects("bad_length", p, i)
    }

    @Test fun unknownVersionAndTypeRejected() {
        for ((j, why) in listOf(DoorbellSealer.json(v = 2) to "unknown_version", DoorbellSealer.json(type = "reboot") to "unknown_type")) {
            val m = DoorbellSealer.doorbell(key, j)
            rejects(why, m["p"]!!, m["i"]!!)
        }
    }

    @Test fun malformedJsonRejected() {
        val (p, i) = DoorbellSealer.seal(key, DoorbellSealer.iv(key, "push-1"), DoorbellSealer.plain("{\"push_id\":\"push-1\""))
        rejects("bad_json", p, i)
    }

    @Test fun shortKeyRejected() = rejects("bad_key", "AAAA", "AAAA", ByteArray(16))
}
