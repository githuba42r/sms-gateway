package com.a42r.smsgateway.sms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.OffsetDateTime
import java.time.ZoneOffset

/** 3GPP TS 23.040 SMS-DELIVER decoding and multipart reassembly against real PDU byte arrays. */
class SmsPduTest {
    private fun hex(s: String) = s.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    /** The classic published example PDU: SMSC +27381000015, sender 27838890001, "hellohello", 1999-03-29 15:16:59 +02:00. */
    @Test fun decodesThePublishedHelloHelloPdu() {
        val p = SmsPdu.parseDeliver(hex("07917283010010F5040BC87238880900F10000993092516195800AE8329BFD4697D9EC37"))!!
        assertEquals("27838890001", p.address)
        assertEquals("hellohello", p.body)
        assertEquals(OffsetDateTime.of(1999, 3, 29, 15, 16, 59, 0, ZoneOffset.ofHours(2)).toInstant().toEpochMilli(), p.timestampMs)
        assertNull(p.concat)
    }

    @Test fun theTestBuilderReproducesThePublishedPdu() {
        val built = PduBuilder.deliver("27838890001", toa = 0xC8, smsc = "07917283010010F5", scts = "99309251619580", gsm7 = "hellohello")
        assertEquals("07917283010010F5040BC87238880900F10000993092516195800AE8329BFD4697D9EC37", built.joinToString("") { "%02X".format(it) })
    }

    /** Hand-computed: UDH 05 00 03 CC 02 01 (48 bits) + 1 fill bit, then "hi" -> D0 69; UDL = 9 septets. */
    @Test fun decodesGsm7WithConcatHeaderAndFillBits() {
        val p = SmsPdu.parseDeliver(hex("0791" + "1614325476F8" + "44" + "0B916114325476F8" + "0000" + "62102131000000" + "09" + "050003CC0201D069"))!!
        assertEquals("+16412345678", p.address)
        assertEquals("hi", p.body)
        assertEquals(ConcatInfo(0xCC, 2, 1), p.concat)
        // 2026-01-12 13:00:00 +00:00
        assertEquals(OffsetDateTime.of(2026, 1, 12, 13, 0, 0, 0, ZoneOffset.UTC).toInstant().toEpochMilli(), p.timestampMs)
    }

    @Test fun decodesUcs2IncludingASurrogatePair() {
        val p = SmsPdu.parseDeliver(hex("00" + "04" + "0B916114325476F8" + "00" + "08" + "62102131000000" + "0A" + "004800690020D83DDE00"))!!
        assertEquals("Hi 😀", p.body)
    }

    @Test fun decodesGsm7ExtensionCharacters() {
        val text = "€ [x] {y} ~ ^ | \\ ok"
        val p = SmsPdu.parseDeliver(PduBuilder.deliver("+61412345678", gsm7 = text))!!
        assertEquals(text, p.body)
        assertEquals("+61412345678", p.address)
    }

    @Test fun decodesTheWholeDefaultAlphabet() {
        val text = "@£\$¥èéùìòÇØøÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCXYZÄÖÑÜ§¿abcxyzäöñüà"
        assertEquals(text, SmsPdu.parseDeliver(PduBuilder.deliver("+61412345678", gsm7 = text))!!.body)
    }

    @Test fun decodesAnAlphanumericSender() {
        val p = SmsPdu.parseDeliver(PduBuilder.deliver("Telstra", alnum = true, gsm7 = "Your bill"))!!
        assertEquals("Telstra", p.address); assertEquals("Your bill", p.body)
    }

    @Test fun sixteenBitConcatReference() {
        val p = SmsPdu.parseDeliver(PduBuilder.deliver("+61412345678", gsm7 = "part", udh = byteArrayOf(0x08, 0x04, 0x12, 0x34, 0x03, 0x02)))!!
        assertEquals(ConcatInfo(0x1234, 3, 2), p.concat); assertEquals("part", p.body)
    }

    @Test fun nationalLanguageShiftIsFlaggedSoThePlatformDecodes() {
        val p = SmsPdu.parseDeliver(PduBuilder.deliver("+61412345678", gsm7 = "x", udh = byteArrayOf(0x25, 0x01, 0x01)))!!
        assertTrue(p.languageShift)
    }

    @Test fun garbageAndNonDeliverPdusAreRejectedNotThrown() {
        assertNull(SmsPdu.parseDeliver(ByteArray(0)))
        assertNull(SmsPdu.parseDeliver(hex("0791")))
        assertNull(SmsPdu.parseDeliver(hex("00" + "01" + "00")))               // SMS-SUBMIT (MTI 01)
        assertNull(SmsPdu.parseDeliver(hex("07917283010010F5040BC87238880900F10000993092516195800AFFFF")))  // truncated user data
    }

    // ---- reassembly ----

    @Test fun multipartIsJoinedInSequenceOrderEvenIfDeliveredOutOfOrder() {
        val a = PduBuilder.deliver("+61412345678", gsm7 = "Hello ", udh = byteArrayOf(0x00, 0x03, 0x07, 0x03, 0x01))
        val b = PduBuilder.deliver("+61412345678", gsm7 = "big ", udh = byteArrayOf(0x00, 0x03, 0x07, 0x03, 0x02))
        val c = PduBuilder.deliver("+61412345678", gsm7 = "world", udh = byteArrayOf(0x00, 0x03, 0x07, 0x03, 0x03))
        val msgs = InboundAssembler.assemble(listOf(c, a, b).map { SmsPdu.parseDeliver(it)!! })
        assertEquals(1, msgs.size); assertEquals("Hello big world", msgs[0].body); assertEquals("+61412345678", msgs[0].address)
    }

    @Test fun multipartUcs2SplitAcrossASurrogatePairStillJoins() {
        val one = PduBuilder.deliverUcs2("+61412345678", "Hi \uD83D", udh = byteArrayOf(0x00, 0x03, 0x09, 0x02, 0x01))
        val two = PduBuilder.deliverUcs2("+61412345678", "\uDE00!", udh = byteArrayOf(0x00, 0x03, 0x09, 0x02, 0x02))
        assertEquals("Hi 😀!", InboundAssembler.assemble(listOf(one, two).map { SmsPdu.parseDeliver(it)!! }).single().body)
    }

    @Test fun twoDifferentMessagesInOneBroadcastStaySeparateAndADuplicatePartIsDropped() {
        val a1 = PduBuilder.deliver("+61400000001", gsm7 = "A1", udh = byteArrayOf(0x00, 0x03, 0x01, 0x02, 0x01))
        val a2 = PduBuilder.deliver("+61400000001", gsm7 = "A2", udh = byteArrayOf(0x00, 0x03, 0x01, 0x02, 0x02))
        val b = PduBuilder.deliver("+61400000002", gsm7 = "B")
        val msgs = InboundAssembler.assemble(listOf(a1, b, a2, a2).map { SmsPdu.parseDeliver(it)!! })
        assertEquals(listOf("A1A2", "B"), msgs.map { it.body })
    }

    @Test fun partsWithoutConcatInfoFromOneSenderAreJoinedInOrder() {
        // What the platform-decoded (3gpp2) path produces: no concat header, delivered together in order.
        val parts = listOf(SmsPart("+61400000001", "one ", 5L, null), SmsPart("+61400000001", "two", 6L, null))
        val m = InboundAssembler.assemble(parts).single()
        assertEquals("one two", m.body); assertEquals(5L, m.timestampMs)
    }

    /**
     * Task 51 M7: the message time is the FIRST part's (sequence 1) timestamp, which is what Android's telephony stores as the
     * provider's `date_sent`: a later history upload then derives the same key and the server keeps one copy, not two.
     */
    @Test fun multipartTimeIsTheFirstPartsTimestampLikeTheProvidersDateSent() {
        val parts = listOf(
            SmsPart("+61400000001", "two", 1_000L, ConcatInfo(7, 2, 2)),     // part 2 arrived first and has the earlier SC time
            SmsPart("+61400000001", "one ", 3_000L, ConcatInfo(7, 2, 1)),
        )
        val m = InboundAssembler.assemble(parts).single()
        assertEquals("one two", m.body); assertEquals(3_000L, m.timestampMs)
    }
}

/** Independent test-side SMS-DELIVER encoder (GSM-7 packing with UDH fill bits, UCS-2), checked against the published PDU above. */
object PduBuilder {
    private const val BASIC = "@£\$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\u001BÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    private val EXT = mapOf('\u000C' to 0x0A, '^' to 0x14, '{' to 0x28, '}' to 0x29, '\\' to 0x2F, '[' to 0x3C, '~' to 0x3D, ']' to 0x3E, '|' to 0x40, '€' to 0x65)

    fun septets(text: String): List<Int> = text.flatMap { ch ->
        EXT[ch]?.let { listOf(0x1B, it) } ?: listOf(BASIC.indexOf(ch).also { require(it >= 0) { "not GSM: $ch" } })
    }

    /** Packs septets LSB first starting at bit [startBit]. */
    fun pack(septets: List<Int>, startBit: Int, into: ByteArray) {
        var bit = startBit
        for (s in septets) {
            for (k in 0 until 7) { if ((s shr k) and 1 == 1) into[bit / 8] = (into[bit / 8].toInt() or (1 shl (bit % 8))).toByte(); bit++ }
        }
    }

    private fun bcd(digits: String): ByteArray {
        val d = if (digits.length % 2 == 1) digits + "F" else digits
        return d.chunked(2).map { ((it[1].digitToIntOrNull() ?: 0xF) shl 4 or it[0].digitToInt()).toByte() }.toByteArray()
    }

    private fun address(addr: String, toa: Int?, alnum: Boolean): ByteArray {
        if (alnum) {
            val s = septets(addr); val bits = s.size * 7; val buf = ByteArray((bits + 7) / 8); pack(s, 0, buf)
            return byteArrayOf(((bits + 3) / 4).toByte(), 0xD0.toByte()) + buf
        }
        val digits = addr.removePrefix("+")
        val t = toa ?: if (addr.startsWith("+")) 0x91 else 0x81
        return byteArrayOf(digits.length.toByte(), t.toByte()) + bcd(digits)
    }

    private fun head(addr: String, toa: Int?, alnum: Boolean, smsc: String, udhi: Boolean, dcs: Int, scts: String): ByteArray {
        val smscB = smsc.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        val fo = if (udhi) 0x44 else 0x04
        return smscB + byteArrayOf(fo.toByte()) + address(addr, toa, alnum) + byteArrayOf(0, dcs.toByte()) + scts.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    }

    fun deliver(addr: String, gsm7: String, toa: Int? = null, alnum: Boolean = false, smsc: String = "00", scts: String = "62102131000000", udh: ByteArray? = null): ByteArray {
        val s = septets(gsm7)
        val udhBytes = udh?.let { byteArrayOf(it.size.toByte()) + it } ?: ByteArray(0)
        val headerBits = udhBytes.size * 8
        val fill = if (udhBytes.isEmpty()) 0 else (7 - headerBits % 7) % 7
        val totalBits = headerBits + fill + s.size * 7
        val ud = ByteArray((totalBits + 7) / 8)
        udhBytes.copyInto(ud)
        pack(s, headerBits + fill, ud)
        val udlSeptets = (headerBits + fill) / 7 + s.size
        return head(addr, toa, alnum, smsc, udh != null, 0x00, scts) + byteArrayOf(udlSeptets.toByte()) + ud
    }

    fun deliverUcs2(addr: String, text: String, udh: ByteArray? = null): ByteArray {
        val udhBytes = udh?.let { byteArrayOf(it.size.toByte()) + it } ?: ByteArray(0)
        // Char by char (not a Charset encoder): a lone surrogate at a part boundary must survive as-is.
        val body = udhBytes + text.flatMap { listOf((it.code shr 8).toByte(), it.code.toByte()) }.toByteArray()
        return head(addr, null, false, "00", udh != null, 0x08, "62102131000000") + byteArrayOf(body.size.toByte()) + body
    }
}
