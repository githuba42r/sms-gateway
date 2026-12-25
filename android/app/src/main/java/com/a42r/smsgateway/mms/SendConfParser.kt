package com.a42r.smsgateway.mms

/** The result of reading an `m-send-conf` PDU (the MMSC's answer, delivered by the platform in `EXTRA_MMS_DATA`). */
sealed interface SendConf {
    /** [status] is the raw X-Mms-Response-Status octet (128 = OK); [messageId] is the MMSC's Message-ID, null if absent. */
    data class Parsed(val status: Int, val messageId: String?, val transactionId: String?) : SendConf {
        val ok: Boolean get() = status == STATUS_OK
    }
    /** Empty, truncated, not an m-send-conf, or without a Response-Status. */
    object Malformed : SendConf

    companion object { const val STATUS_OK = 0x80 }
}

/**
 * Tiny `m-send-conf` reader (OMA MMS 1.2 binary encapsulation): walks the headers, keeps Message-Type, Transaction-Id,
 * Response-Status and Message-ID, skips every other header by its WSP value form. Never throws: bad input is [SendConf.Malformed].
 */
object SendConfParser {
    private const val MESSAGE_TYPE = 0x0C
    private const val TRANSACTION_ID = 0x18
    private const val RESPONSE_STATUS = 0x12
    private const val MESSAGE_ID = 0x0B
    private const val SEND_CONF = 0x81

    fun parse(pdu: ByteArray?): SendConf {
        if (pdu == null || pdu.size < 2) return SendConf.Malformed
        return try { read(pdu) } catch (e: IndexOutOfBoundsException) { SendConf.Malformed } catch (e: IllegalArgumentException) { SendConf.Malformed }
    }

    private fun read(p: ByteArray): SendConf {
        var i = 0
        var type: Int? = null; var status: Int? = null; var messageId: String? = null; var txid: String? = null
        fun u(at: Int) = p[at].toInt() and 0xFF
        while (i < p.size) {
            val h = u(i)
            if (h < 0x80) break                                  // not a header name: the (absent) body, stop
            val field = h and 0x7F; i++
            when (field) {
                MESSAGE_TYPE -> { type = u(i); i++ }
                RESPONSE_STATUS -> { status = u(i); i++ }
                TRANSACTION_ID -> { val (s, n) = text(p, i); txid = s; i = n }
                MESSAGE_ID -> { val (s, n) = text(p, i); messageId = s; i = n }
                else -> i = skipValue(p, i)
            }
        }
        if (type != SEND_CONF || status == null) return SendConf.Malformed
        return SendConf.Parsed(status, messageId?.takeIf { it.isNotEmpty() }, txid)
    }

    /** A text-string: optional 0x7F quote, bytes, NUL. Throws if the NUL is missing (truncated). */
    private fun text(p: ByteArray, from: Int): Pair<String, Int> {
        var i = from
        if (i < p.size && (p[i].toInt() and 0xFF) == 0x7F) i++
        val s = i
        while (p[i].toInt() != 0) i++               // IndexOutOfBounds if truncated
        return String(p, s, i - s, Charsets.UTF_8) to i + 1
    }

    /** Skip one generic WSP header value: short integer, value-length form, or text. */
    private fun skipValue(p: ByteArray, from: Int): Int {
        val b = p[from].toInt() and 0xFF
        return when {
            b >= 0x80 -> from + 1
            b < 31 -> from + 1 + b
            b == 31 -> {
                var i = from + 1; var n = 0
                while (true) { val c = p[i++].toInt() and 0xFF; n = (n shl 7) or (c and 0x7F); require(n <= 1 shl 20); if (c and 0x80 == 0) break }
                i + n
            }
            else -> text(p, from).second
        }.also { if (it > p.size) throw IndexOutOfBoundsException() }
    }
}
