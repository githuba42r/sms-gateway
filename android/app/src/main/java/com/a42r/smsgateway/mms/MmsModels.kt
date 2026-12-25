package com.a42r.smsgateway.mms

/** Cheap first look at a provider row (`content://mms`): enough to compute the key and skip what is already known. */
data class MmsHead(val id: Long, val dateMs: Long, val msgBox: Int, val mId: String?) {
    val direction: String get() = if (msgBox == MmsMapper.BOX_SENT) "out" else "in"
    val key: String get() = MmsKey.of(direction, mId, id, dateMs / 1000)
}

data class MmsAddr(val address: String, val type: Int)

/** One `content://mms/part` row. [text] is set for `text/plain` parts. Names and text are message content: never log them. */
data class MmsPartMeta(val id: Long, val seq: Int, val contentType: String?, val name: String?, val text: String?)

/** A provider MMS with its addresses and parts, ready for [MmsMapper.assemble]. [subject] is already decoded. */
data class MmsRow(val head: MmsHead, val subject: String?, val subId: Int?, val addrs: List<MmsAddr>, val parts: List<MmsPartMeta>)

/** The telephony provider's MMS tables, read-only, behind a seam so the JVM tests never touch Android. */
interface MmsSource {
    /** READ_SMS granted. */
    fun canRead(): Boolean
    /** Downloaded MMS only (inbox `m_type` 132, sent `m_type` 128), ordered (date, _id): rows with date >= [sinceMs] after ([afterDateMs], [afterId]). */
    fun heads(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<MmsHead>
    /**
     * The same kind of rows, ordered by `_id` only: rows with `_id` > [afterId]. The live scan uses it as a second, date-independent
     * watermark (a message the default app finished downloading hours after its provider date still gets a new, higher `_id`).
     * Null = this provider cannot answer (or the query failed): the caller falls back to the date window alone.
     */
    fun headsAfterId(afterId: Long, limit: Int): List<MmsHead>? = null
    /** The full row; null if it is gone. */
    fun load(id: Long): MmsRow?
    /** Notifications (`m_type` 130) newer than [sinceMs]: MMS the default app has not downloaded (yet). */
    fun waitingNotifications(sinceMs: Long): Int
    /** A fresh stream over a part's bytes (`content://mms/part/{id}`); null if it cannot be opened (deleted on the phone). */
    fun openPart(partId: Long): java.io.InputStream?
}

/** A binary part kept as a reference into the provider (no bytes are copied). */
@kotlinx.serialization.Serializable
data class StoredPart(val id: Long, val contentType: String, val name: String?)

/** One MMS ready for the outbox. Message content: never log it. */
data class InboundMms(
    val key: String, val direction: String, val address: String, val participants: List<String>, val subject: String?, val body: String,
    val subId: Int?, val tsMs: Long, val mmsMessageId: String?, val providerId: Long, val parts: List<StoredPart>,
)

/** Provider row to [InboundMms]: which parts are text, which are media, who the participants are. Pure. */
object MmsMapper {
    const val BOX_INBOX = 1
    const val BOX_SENT = 2
    const val M_TYPE_SEND_REQ = 128
    const val M_TYPE_NOTIFICATION_IND = 130
    const val M_TYPE_RETRIEVE_CONF = 132
    const val ADDR_BCC = 129; const val ADDR_CC = 130; const val ADDR_FROM = 137; const val ADDR_TO = 151
    const val MAX_CONTENT_PARTS = 10
    const val MAX_PARTICIPANTS = 19
    /** The server refuses (422 `bad_subject`, the whole MMS parked) a received subject longer than this, so it is cut here. */
    const val MAX_SUBJECT_CHARS = 200
    /** The server refuses a part `content_type` longer than this (422 `bad_parts`); a longer one is sent as octet-stream. */
    const val MAX_CONTENT_TYPE_CHARS = 100
    const val UNKNOWN_SENDER = "unknown"
    private const val INSERT_TOKEN = "insert-address-token"

    /** A downloaded inbound (inbox + retrieve-conf) or sent (sent + send-req) MMS is stored; notifications and everything else are not. */
    fun isStorable(msgBox: Int, mType: Int) = (msgBox == BOX_INBOX && mType == M_TYPE_RETRIEVE_CONF) || (msgBox == BOX_SENT && mType == M_TYPE_SEND_REQ)

    /** The provider keeps the subject as the raw bytes read as ISO-8859-1 plus a charset (MIBenum); UTF-8 (106) is by far the usual one. */
    fun decodeSubject(sub: String?, charset: Int?): String? {
        if (sub.isNullOrEmpty()) return null
        val bytes = sub.toByteArray(Charsets.ISO_8859_1)
        val decoded = when (charset) {
            null, 0, 106 -> strictUtf8(bytes) ?: sub
            3 -> String(bytes, Charsets.US_ASCII)
            4 -> sub
            else -> strictUtf8(bytes) ?: sub
        }
        return decoded.trim().takeIf { it.isNotEmpty() }
    }

    private fun strictUtf8(b: ByteArray): String? = try {
        Charsets.UTF_8.newDecoder().onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
            .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT).decode(java.nio.ByteBuffer.wrap(b)).toString()
    } catch (e: java.nio.charset.CharacterCodingException) { null }

    /** Same subscriber: digits only, compared by their last nine digits (national and international forms of one number match). */
    fun sameNumber(a: String, b: String): Boolean {
        val x = a.filter(Char::isDigit); val y = b.filter(Char::isDigit)
        if (x.length < 6 || y.length < 6) return a.trim().equals(b.trim(), ignoreCase = true)
        val n = minOf(9, x.length, y.length)
        return x.takeLast(n) == y.takeLast(n)
    }

    fun assemble(row: MmsRow, ownNumbers: List<String>): InboundMms {
        val head = row.head
        val dir = head.direction
        fun clean(a: MmsAddr): String? = a.address.trim().takeIf { it.isNotEmpty() && !it.equals(INSERT_TOKEN, true) && !it.equals("null", true) }
        fun own(a: String) = ownNumbers.any { sameNumber(it, a) }
        val from = row.addrs.filter { it.type == ADDR_FROM }.mapNotNull(::clean).firstOrNull()
        val others = row.addrs.filter { it.type == ADDR_TO || it.type == ADDR_CC }.mapNotNull(::clean).filterNot(::own).distinct()
        val address: String; val participants: List<String>
        if (dir == "in") {
            address = from ?: others.firstOrNull() ?: UNKNOWN_SENDER
            participants = others.filterNot { sameNumber(it, address) }.take(MAX_PARTICIPANTS)
        } else {
            address = others.firstOrNull() ?: UNKNOWN_SENDER
            participants = others.drop(1).take(MAX_PARTICIPANTS)
        }
        val sorted = row.parts.sortedWith(compareBy({ it.seq }, { it.id }))
        val text = sorted.filter { isText(it) }.mapNotNull { it.text?.takeIf { t -> t.isNotBlank() } }.joinToString("\n")
        val media = sorted.filter { isMedia(it) }.take(MAX_CONTENT_PARTS)
            .map { StoredPart(it.id, contentType(it.contentType!!), cleanName(it.name)) }
        return InboundMms(head.key, dir, address, participants, row.subject?.let { truncate(it, MAX_SUBJECT_CHARS) }, truncate(text), row.subId?.takeIf { it >= 0 }, head.dateMs,
            head.mId?.takeIf { it.isNotEmpty() }?.take(128), head.id, media)
    }

    /** The part's media type without parameters, lower case; an implausibly long one becomes octet-stream (the server sniffs the bytes anyway). */
    fun contentType(raw: String): String = raw.substringBefore(';').trim().lowercase().let { if (it.length > MAX_CONTENT_TYPE_CHARS) "application/octet-stream" else it }

    private fun base(p: MmsPartMeta) = p.contentType?.substringBefore(';')?.trim()?.lowercase().orEmpty()
    private fun isText(p: MmsPartMeta) = base(p) == "text/plain"
    private fun isMedia(p: MmsPartMeta): Boolean { val t = base(p); return t.isNotEmpty() && t != "application/smil" && t != "text/plain" }

    /** Display name only: no path, no control characters, at most 100 chars. */
    fun cleanName(n: String?): String? = n?.substringAfterLast('/')?.filter { it.code >= 0x20 && it.code != 0x7F }?.trim()?.take(100)?.takeIf { it.isNotEmpty() }

    /** The server's 5,000 character body limit (a longer text is cut, never refused). */
    fun truncate(s: String, max: Int = com.a42r.smsgateway.sms.MessageLimits.MAX_BODY_CHARS): String =
        if (s.length <= max) s else s.substring(0, if (Character.isHighSurrogate(s[max - 1])) max - 1 else max)
}

/** Reads a text part from a stream without ever holding more than the server can use (the body is cut at 5,000 characters anyway). */
object MmsText {
    const val MAX_BYTES = 64 * 1024
    fun readBounded(input: java.io.InputStream): String {
        val buf = java.io.ByteArrayOutputStream()
        val chunk = ByteArray(8192)
        while (buf.size() < MAX_BYTES) {
            val n = input.read(chunk, 0, minOf(chunk.size, MAX_BYTES - buf.size()))
            if (n < 0) break
            buf.write(chunk, 0, n)
        }
        return String(buf.toByteArray(), Charsets.UTF_8)
    }
}
