package com.a42r.smsgateway.sms

import java.time.LocalDateTime
import java.time.ZoneOffset

/** Concatenation header (UDH IE 0x00 / 0x08): reference, total parts, this part's 1-based sequence number. */
data class ConcatInfo(val ref: Int, val total: Int, val seq: Int)

/**
 * One received PDU, decoded. Contains message content: never log it. [address] null = the network sent none.
 * [languageShift] = a national language shift table is in use (only the platform decoder renders those correctly).
 */
data class SmsPart(val address: String?, val body: String, val timestampMs: Long?, val concat: ConcatInfo?, val languageShift: Boolean = false)

/** A reassembled message (all parts of one concatenated SMS, in sequence order). */
data class AssembledSms(val address: String?, val body: String, val timestampMs: Long?)

/**
 * Pure 3GPP TS 23.040 SMS-DELIVER decoder for the `pdus` of an SMS_RECEIVED broadcast in `3gpp` format (leading SMSC field
 * included). The app uses the platform's SmsMessage for text, sender and time and this decoder for what the platform does not
 * expose (the concatenation header, so parts are ordered and grouped correctly) and as a fallback when the platform cannot
 * decode a part. GSM-7 default alphabet + extension table, 8-bit and UCS-2 (char by char, so a surrogate pair split across two
 * parts survives the join). Never throws: anything malformed or not a DELIVER is null.
 */
object SmsPdu {
    private const val ESC = 0x1B
    private const val BASIC = "@£\$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\u001BÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    private val EXT = mapOf(0x0A to '\u000C', 0x14 to '^', 0x28 to '{', 0x29 to '}', 0x2F to '\\', 0x3C to '[', 0x3D to '~', 0x3E to ']', 0x40 to '|', 0x65 to '€')

    private enum class Alphabet { GSM7, EIGHT_BIT, UCS2 }

    fun parseDeliver(pdu: ByteArray): SmsPart? = try { parse(pdu) } catch (e: IndexOutOfBoundsException) { null } catch (e: IllegalArgumentException) { null }

    private fun u(b: ByteArray, i: Int): Int = b[i].toInt() and 0xFF

    private fun parse(pdu: ByteArray): SmsPart? {
        var i = 0
        val smscLen = u(pdu, i++); i += smscLen
        val fo = u(pdu, i++)
        if (fo and 0x03 != 0) return null                      // TP-MTI 00 = SMS-DELIVER
        val udhi = fo and 0x40 != 0
        val oaDigits = u(pdu, i++); val toa = u(pdu, i++)
        val oaOctets = (oaDigits + 1) / 2
        require(i + oaOctets <= pdu.size)
        val address = if (toa and 0x70 == 0x50) {
            gsm7(pdu, i * 8, (oaDigits * 4) / 7).toString()
        } else {
            val sb = StringBuilder()
            for (k in 0 until oaOctets) {
                val b = u(pdu, i + k)
                for (nib in intArrayOf(b and 0x0F, b shr 4)) if (sb.length < oaDigits) when (nib) {
                    in 0..9 -> sb.append('0' + nib); 0xA -> sb.append('*'); 0xB -> sb.append('#'); 0xC -> sb.append('a'); 0xD -> sb.append('b'); 0xE -> sb.append('c')
                }
            }
            (if (toa and 0x70 == 0x10 && sb.isNotEmpty()) "+" else "") + sb
        }
        i += oaOctets
        i++                                                         // TP-PID
        val dcs = u(pdu, i++)
        val ts = scts(pdu, i); i += 7
        val udl = u(pdu, i++)
        val alphabet = alphabet(dcs) ?: return null
        var concat: ConcatInfo? = null; var shift = false
        var headerOctets = 0
        if (udhi) {
            val udhl = u(pdu, i); headerOctets = udhl + 1
            require(i + headerOctets <= pdu.size)
            var j = i + 1
            while (j + 1 < i + headerOctets) {
                val iei = u(pdu, j); val len = u(pdu, j + 1); val d = j + 2
                require(d + len <= i + headerOctets)
                when {
                    iei == 0x00 && len == 3 -> concat = ConcatInfo(u(pdu, d), u(pdu, d + 1), u(pdu, d + 2))
                    iei == 0x08 && len == 4 -> concat = ConcatInfo((u(pdu, d) shl 8) or u(pdu, d + 1), u(pdu, d + 2), u(pdu, d + 3))
                    iei == 0x24 || iei == 0x25 -> shift = true
                }
                j = d + len
            }
        }
        val body = when (alphabet) {
            Alphabet.GSM7 -> {
                val headerBits = headerOctets * 8
                val fill = if (headerOctets == 0) 0 else (7 - headerBits % 7) % 7
                val headerSeptets = (headerBits + fill) / 7
                val count = udl - headerSeptets
                require(count >= 0 && i + (udl * 7 + 7) / 8 <= pdu.size)
                gsm7(pdu, i * 8 + headerBits + fill, count).toString()
            }
            Alphabet.UCS2, Alphabet.EIGHT_BIT -> {
                require(udl >= headerOctets && i + udl <= pdu.size)
                val start = i + headerOctets; val end = i + udl
                if (alphabet == Alphabet.UCS2) {
                    val sb = StringBuilder()
                    var k = start
                    while (k + 1 < end) { sb.append(((u(pdu, k) shl 8) or u(pdu, k + 1)).toChar()); k += 2 }
                    sb.toString()
                } else String(pdu, start, end - start, Charsets.ISO_8859_1)
            }
        }
        return SmsPart(address, body, ts, concat, shift)
    }

    private fun alphabet(dcs: Int): Alphabet? = when {
        dcs and 0xC0 == 0x00 || dcs and 0xC0 == 0x40 -> {          // general data coding (with or without automatic deletion)
            if (dcs and 0x20 != 0) null                             // compressed: unsupported
            else when ((dcs shr 2) and 0x03) { 0 -> Alphabet.GSM7; 1 -> Alphabet.EIGHT_BIT; 2 -> Alphabet.UCS2; else -> null }
        }
        dcs and 0xF0 == 0xF0 -> if (dcs and 0x04 == 0) Alphabet.GSM7 else Alphabet.EIGHT_BIT
        dcs and 0xF0 == 0xC0 || dcs and 0xF0 == 0xD0 -> Alphabet.GSM7    // message waiting indication groups
        dcs and 0xF0 == 0xE0 -> Alphabet.UCS2
        else -> null
    }

    /** [count] septets starting at bit [startBit], LSB first; ESC + code = the extension table. */
    private fun gsm7(b: ByteArray, startBit: Int, count: Int): StringBuilder {
        val sb = StringBuilder(count)
        var escape = false
        for (n in 0 until count) {
            val bit = startBit + n * 7
            val lo = u(b, bit / 8); val hi = if (bit / 8 + 1 < b.size) u(b, bit / 8 + 1) else 0
            val s = (((hi shl 8) or lo) shr (bit % 8)) and 0x7F
            if (escape) { sb.append(EXT[s] ?: BASIC[s]); escape = false }
            else if (s == ESC) escape = true
            else sb.append(BASIC[s])
        }
        return sb
    }

    /** TP-SCTS: 7 swapped-nibble BCD octets (YY MM DD hh mm ss TZ), TZ in quarter hours with a sign bit. Null if invalid. */
    private fun scts(b: ByteArray, at: Int): Long? {
        require(at + 7 <= b.size)
        fun bcd(x: Int) = (x and 0x0F) * 10 + ((x shr 4) and 0x0F)
        return try {
            val yy = bcd(u(b, at)); val year = if (yy >= 90) 1900 + yy else 2000 + yy
            val local = LocalDateTime.of(year, bcd(u(b, at + 1)), bcd(u(b, at + 2)), bcd(u(b, at + 3)), bcd(u(b, at + 4)), bcd(u(b, at + 5)))
            val tz = u(b, at + 6)
            val quarters = (tz and 0x07) * 10 + ((tz shr 4) and 0x0F)
            val offsetS = quarters * 15 * 60 * (if (tz and 0x08 != 0) -1 else 1)
            local.toInstant(ZoneOffset.ofTotalSeconds(offsetS)).toEpochMilli()
        } catch (e: java.time.DateTimeException) { null }
    }
}

/**
 * Joins the parts of one SMS_RECEIVED broadcast into messages. The platform normally delivers all parts of exactly one message,
 * in order; this also copes with out-of-order parts, a repeated part, and parts of two messages in one broadcast. Parts with a
 * concat header are grouped by (sender, reference, total) and ordered by sequence; parts without one (single-part messages, or
 * the platform-decoded 3gpp2 path that carries no header) are joined per sender in delivery order. The message time is the
 * first part's timestamp (as the SMS provider's `date_sent`).
 */
object InboundAssembler {
    fun assemble(parts: List<SmsPart>): List<AssembledSms> {
        val groups = LinkedHashMap<Triple<String?, Int?, Int?>, MutableList<SmsPart>>()
        for (p in parts) groups.getOrPut(Triple(p.address, p.concat?.ref, p.concat?.total)) { mutableListOf() } += p
        return groups.values.map { g ->
            val ordered = if (g.all { it.concat != null }) g.distinctBy { it.concat!!.seq }.sortedBy { it.concat!!.seq } else g
            // The first part's time (sequence 1 / first delivered) is what telephony stores as the provider's `date_sent`, so a later
            // history upload derives the same key; the earliest part time is only the fallback when the first has none.
            AssembledSms(ordered.first().address, ordered.joinToString("") { it.body }, ordered.first().timestampMs ?: ordered.mapNotNull { it.timestampMs }.minOrNull())
        }
    }
}
