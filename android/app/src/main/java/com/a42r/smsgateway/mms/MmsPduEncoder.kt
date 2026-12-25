package com.a42r.smsgateway.mms

import java.io.ByteArrayOutputStream
import java.security.MessageDigest

/** One media part of an outgoing MMS. [data] is the attachment's bytes: never log it. */
class MmsMediaPart(val contentType: String, val name: String, val data: ByteArray)

/**
 * What to encode. [to] is an E.164 number. [text] and [subject] may be null/blank. [transactionId] is random per send.
 * Message content: never log it.
 */
class MmsSendSpec(
    val to: String,
    val subject: String?,
    val text: String?,
    val attachments: List<MmsMediaPart>,
    val transactionId: String,
)

/**
 * Minimal OMA MMS 1.2 `m-send-req` encoder (binary encapsulation, WAP-230 WSP header encodings) for
 * `SmsManager.sendMultimediaMessage`. Pure Kotlin, no Android classes: JVM-tested against the golden vectors in
 * `docs/test-vectors-mms.json`. Written from OMA-TS-MMS_ENC-V1_2 and the well-known content-type table; no GPL code.
 *
 * Header order is the one the specification requires first (message type, transaction id, version), then From, To, Subject,
 * class, reports, and the multipart/related Content-Type last. Parts: SMIL first, then the text, then the media.
 */
object MmsPduEncoder {
    private const val H_MESSAGE_TYPE = 0x8C
    private const val H_TRANSACTION_ID = 0x98
    private const val H_VERSION = 0x8D
    private const val H_FROM = 0x89
    private const val H_TO = 0x97
    private const val H_SUBJECT = 0x96
    private const val H_MESSAGE_CLASS = 0x8A
    private const val H_DELIVERY_REPORT = 0x86
    private const val H_READ_REPORT = 0x90
    private const val H_CONTENT_TYPE = 0x84

    private const val V_SEND_REQ = 0x80
    private const val V_VERSION_1_2 = 0x92
    private const val V_INSERT_ADDRESS_TOKEN = 0x81
    private const val V_CLASS_PERSONAL = 0x80
    private const val V_NO = 0x81
    private const val CT_MULTIPART_RELATED = 0xB3      // well-known type 51 (0x33) | 0x80
    private const val P_CHARSET = 0x81
    private const val P_NAME_DEPRECATED = 0x85          // what the AOSP composer writes; parsers accept it and 0x97
    private const val P_START_RELATED = 0x8A
    private const val P_TYPE_RELATED = 0x89
    private const val H_PART_CONTENT_LOCATION = 0x8E
    private const val H_PART_CONTENT_ID = 0xC0
    private const val CHARSET_UTF8 = 0xEA                // MIBenum 106 as a short integer
    const val MAX_NAME_CHARS = 40
    const val SMIL_LOCATION = "smil.xml"
    const val SMIL_CONTENT_ID = "<smil>"

    /** Well-known content type numbers (WAP-230 table 40) for the types we send. Anything else is written as text. */
    private val WELL_KNOWN = mapOf(
        "text/plain" to 3, "text/x-vcard" to 7, "image/gif" to 29, "image/jpeg" to 30, "image/png" to 32,
    )

    fun encode(spec: MmsSendSpec): ByteArray {
        val names = locations(spec.attachments)
        val text = spec.text?.takeIf { it.isNotBlank() }
        val parts = ArrayList<Entry>()
        parts += Entry("application/smil", SMIL_LOCATION, SMIL_CONTENT_ID, false, smil(text != null, spec.attachments, names).toByteArray(Charsets.UTF_8))
        if (text != null) parts += Entry("text/plain", "text_0.txt", "<text_0>", true, text.toByteArray(Charsets.UTF_8))
        spec.attachments.forEachIndexed { i, a -> parts += Entry(normalizeType(a.contentType), names[i], "<${names[i]}>", isText(a.contentType), a.data) }

        val out = ByteArrayOutputStream()
        out.write(H_MESSAGE_TYPE); out.write(V_SEND_REQ)
        out.write(H_TRANSACTION_ID); textString(out, spec.transactionId)
        out.write(H_VERSION); out.write(V_VERSION_1_2)
        out.write(H_FROM); out.write(1); out.write(V_INSERT_ADDRESS_TOKEN)
        out.write(H_TO); textString(out, spec.to + "/TYPE=PLMN")
        spec.subject?.let(::stripControls)?.takeIf { it.isNotBlank() }?.let { s ->
            val b = s.toByteArray(Charsets.UTF_8)
            val q = if (b.isNotEmpty() && (b[0].toInt() and 0xFF) > 0x7F) 1 else 0
            out.write(H_SUBJECT); valueLength(out, 1 + q + b.size + 1); out.write(CHARSET_UTF8)
            if (q == 1) out.write(0x7F)
            out.write(b); out.write(0)
        }
        out.write(H_MESSAGE_CLASS); out.write(V_CLASS_PERSONAL)
        out.write(H_DELIVERY_REPORT); out.write(V_NO)
        out.write(H_READ_REPORT); out.write(V_NO)

        // Content-Type: multipart/related; start=<smil>; type=application/smil
        val ct = ByteArrayOutputStream()
        ct.write(CT_MULTIPART_RELATED)
        ct.write(P_START_RELATED); textString(ct, SMIL_CONTENT_ID)
        ct.write(P_TYPE_RELATED); textString(ct, "application/smil")
        out.write(H_CONTENT_TYPE); valueLength(out, ct.size()); out.write(ct.toByteArray())

        uintvar(out, parts.size)
        for (p in parts) {
            val h = entryHeaders(p)
            uintvar(out, h.size); uintvar(out, p.data.size)
            out.write(h); out.write(p.data)
        }
        return out.toByteArray()
    }

    /** Hex SHA-256-free helper for the vectors file: lowercase hex of [b]. */
    fun hex(b: ByteArray): String = b.joinToString("") { "%02x".format(it) }

    private class Entry(val contentType: String, val location: String, val contentId: String, val text: Boolean, val data: ByteArray)

    private fun entryHeaders(p: Entry): ByteArray {
        val h = ByteArrayOutputStream()
        val ct = ByteArrayOutputStream()
        val wk = WELL_KNOWN[p.contentType]
        if (wk != null) ct.write(0x80 or wk) else textString(ct, p.contentType)
        ct.write(P_NAME_DEPRECATED); textString(ct, p.location)
        if (p.text) { ct.write(P_CHARSET); ct.write(CHARSET_UTF8) }
        valueLength(h, ct.size()); h.write(ct.toByteArray())
        h.write(H_PART_CONTENT_LOCATION); textString(h, p.location)
        h.write(H_PART_CONTENT_ID); h.write(0x22); h.write(p.contentId.toByteArray(Charsets.US_ASCII)); h.write(0)
        return h.toByteArray()
    }

    /** A NUL or other control byte would end a WSP text-string early and corrupt the PDU (the input is server-signed: robustness only). */
    internal fun stripControls(s: String): String = s.filterNot { it < ' ' || it == '\u007f' }

    private fun isText(contentType: String) = normalizeType(contentType).startsWith("text/")

    /** `text/x-vcard` and `text/vcard` are the same thing; types are lower-cased and stripped of parameters. */
    fun normalizeType(t: String): String {
        val base = stripControls(t).substringBefore(';').trim().lowercase()
        return if (base == "text/vcard") "text/x-vcard" else base
    }

    /** Unique, ASCII-only content locations for the attachments (`[A-Za-z0-9._-]`, at most [MAX_NAME_CHARS], extension kept). */
    fun locations(attachments: List<MmsMediaPart>): List<String> {
        val used = HashSet<String>(listOf(SMIL_LOCATION, "text_0.txt"))
        return attachments.mapIndexed { i, a ->
            val base = sanitizeName(a.name).ifEmpty { "file_$i" }
            var n = base; var k = 1
            while (!used.add(n.lowercase())) { n = "${k++}_$base".take(MAX_NAME_CHARS) }
            n
        }
    }

    fun sanitizeName(raw: String): String {
        val last = raw.substringAfterLast('/').substringAfterLast('\\')
        val ascii = buildString { for (c in last) append(if (c.code in 0x21..0x7E && (c.isLetterOrDigit() || c == '.' || c == '-' || c == '_')) c else '_') }
        val collapsed = ascii.replace(Regex("_+"), "_").trim('_', '.')
        if (collapsed.length <= MAX_NAME_CHARS) return collapsed
        val dot = collapsed.lastIndexOf('.')
        val ext = if (dot > 0 && collapsed.length - dot <= 8) collapsed.substring(dot) else ""
        return collapsed.take(MAX_NAME_CHARS - ext.length) + ext
    }

    /** A standard single-region-per-kind SMIL layout; the text goes with the first media part. All `src` values are the content locations. */
    fun smil(hasText: Boolean, attachments: List<MmsMediaPart>, names: List<String>): String {
        fun esc(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")
        val b = StringBuilder()
        b.append("<smil><head><layout><root-layout width=\"320\" height=\"480\"/>")
        b.append("<region id=\"Image\" left=\"0\" top=\"0\" width=\"320\" height=\"320\" fit=\"meet\"/>")
        b.append("<region id=\"Text\" left=\"0\" top=\"320\" width=\"320\" height=\"160\" fit=\"meet\"/>")
        b.append("</layout></head><body>")
        if (attachments.isEmpty()) {
            if (hasText) b.append("<par dur=\"5000ms\"><text src=\"text_0.txt\" region=\"Text\"/></par>")
        } else attachments.forEachIndexed { i, a ->
            val t = normalizeType(a.contentType)
            val tag = when { t.startsWith("image/") -> "img"; t.startsWith("video/") -> "video"; t.startsWith("audio/") -> "audio"; else -> "ref" }
            val region = if (tag == "img" || tag == "video") " region=\"Image\"" else if (tag == "ref") " region=\"Image\"" else ""
            b.append("<par dur=\"5000ms\"><").append(tag).append(" src=\"").append(esc(names[i])).append('"').append(region).append("/>")
            if (i == 0 && hasText) b.append("<text src=\"text_0.txt\" region=\"Text\"/>")
            b.append("</par>")
        }
        b.append("</body></smil>")
        return b.toString()
    }

    // ---- WSP primitives ----

    private fun textString(o: ByteArrayOutputStream, s: String) {
        val b = s.toByteArray(Charsets.UTF_8)
        if (b.isNotEmpty() && (b[0].toInt() and 0xFF) > 0x7F) o.write(0x7F)
        o.write(b); o.write(0)
    }

    /** Value-length: one octet below 31, else 0x1F and a uintvar. */
    private fun valueLength(o: ByteArrayOutputStream, n: Int) { if (n < 31) o.write(n) else { o.write(0x1F); uintvar(o, n) } }

    private fun uintvar(o: ByteArrayOutputStream, value: Int) {
        var v = value
        val tmp = IntArray(5); var n = 0
        do { tmp[n++] = v and 0x7F; v = v ushr 7 } while (v != 0)
        for (i in n - 1 downTo 0) o.write(tmp[i] or if (i != 0) 0x80 else 0)
    }

    fun sha256Hex(b: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(b))
}
