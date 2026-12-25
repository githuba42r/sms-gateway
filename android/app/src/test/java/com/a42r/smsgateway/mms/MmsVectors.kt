package com.a42r.smsgateway.mms

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File

/** `docs/test-vectors-mms.json`, shared with the server's tests (it reads `sniff`). */
object MmsVectors {
    val root: JsonObject by lazy {
        val f = File("../../docs/test-vectors-mms.json").takeIf { it.exists() } ?: File("docs/test-vectors-mms.json")
        Json.parseToJsonElement(f.readText()).jsonObject
    }
    fun array(name: String): List<JsonObject> = root[name]!!.jsonArray.map { it.jsonObject }
}

fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
fun JsonObject.int(k: String): Int? = str(k)?.toIntOrNull()
fun String.hexBytes(): ByteArray = ByteArray(length / 2) { substring(it * 2, it * 2 + 2).toInt(16).toByte() }
fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it) }
@Suppress("unused") private val keepImports: JsonArray? = null

/** A reader of the m-send-req we write, deliberately independent of the encoder's code (it follows OMA-TS-MMS_ENC-V1_2 and WAP-230). */
class DecodedPart(val contentType: String, val name: String?, val charset: Int?, val location: String?, val contentId: String?, val data: ByteArray)
class DecodedPdu(
    val messageType: Int, val transactionId: String?, val version: Int?, val fromToken: Boolean, val to: String?,
    val subject: String?, val messageClass: Int?, val deliveryReport: Int?, val readReport: Int?,
    val contentTypeMedia: Int?, val start: String?, val type: String?, val parts: List<DecodedPart>,
)

object MmsPduTestDecoder {
    private val TYPES = mapOf(3 to "text/plain", 7 to "text/x-vcard", 29 to "image/gif", 30 to "image/jpeg", 32 to "image/png", 51 to "application/vnd.wap.multipart.related")

    fun decode(p: ByteArray): DecodedPdu {
        var i = 0
        fun u() = p[i++].toInt() and 0xFF
        fun uintvar(): Int { var n = 0; while (true) { val c = u(); n = (n shl 7) or (c and 0x7F); if (c and 0x80 == 0) return n } }
        fun text(): String { if ((p[i].toInt() and 0xFF) == 0x7F) i++; val s = i; while (p[i].toInt() != 0) i++; return String(p, s, i - s, Charsets.UTF_8).also { i++ } }
        fun valueLength(): Int { val b = u(); return if (b < 31) b else { check(b == 31); uintvar() } }
        var type = -1; var tx: String? = null; var ver: Int? = null; var from = false; var to: String? = null; var subj: String? = null
        var cls: Int? = null; var dr: Int? = null; var rr: Int? = null; var media: Int? = null; var start: String? = null; var ctype: String? = null
        while (true) {
            val h = u()
            when (h) {
                0x8C -> type = u()
                0x98 -> tx = text()
                0x8D -> ver = u()
                0x89 -> { check(valueLength() == 1); from = u() == 0x81 }
                0x97 -> to = text()
                0x96 -> { val end = valueLength().let { i + it }; check(u() == 0xEA); subj = text(); check(i == end) }
                0x8A -> cls = u()
                0x86 -> dr = u()
                0x90 -> rr = u()
                0x84 -> {
                    val end = valueLength().let { i + it }
                    media = u()
                    while (i < end) when (u()) { 0x8A -> start = text(); 0x89 -> ctype = text(); else -> error("param") }
                    check(i == end)
                }
                else -> error("unexpected header 0x%02x".format(h))
            }
            if (h == 0x84) break
        }
        val n = uintvar()
        val parts = (0 until n).map {
            val hl = uintvar(); val dl = uintvar(); val hend = i + hl
            val ctEnd = valueLength().let { i + it }
            val first = p[i].toInt() and 0xFF
            val ct = if (first >= 0x80) { i++; TYPES[first and 0x7F] ?: error("type $first") } else text()
            var name: String? = null; var charset: Int? = null
            while (i < ctEnd) when (u()) { 0x85 -> name = text(); 0x81 -> charset = u(); else -> error("part param") }
            check(i == ctEnd)
            var loc: String? = null; var cid: String? = null
            while (i < hend) when (u()) { 0x8E -> loc = text(); 0xC0 -> { check(u() == 0x22); cid = text() }; else -> error("part header") }
            check(i == hend)
            val data = p.copyOfRange(i, i + dl); i += dl
            DecodedPart(ct, name, charset, loc, cid, data)
        }
        check(i == p.size) { "trailing bytes" }
        return DecodedPdu(type, tx, ver, from, to, subj, cls, dr, rr, media, start, ctype, parts)
    }
}
