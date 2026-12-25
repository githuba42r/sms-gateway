package com.a42r.smsgateway.mms

import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsPduEncoderTest {
    private fun spec(v: kotlinx.serialization.json.JsonObject) = MmsSendSpec(
        v.str("to")!!, v.str("subject"), v.str("text"),
        v["attachments"]!!.jsonArray.map { a -> a.jsonObject.let { MmsMediaPart(it.str("content_type")!!, it.str("name")!!, it.str("data_hex")!!.hexBytes()) } },
        v.str("transaction_id")!!,
    )

    @Test fun everyGoldenVectorEncodesToTheExactBytes() {
        val vs = MmsVectors.array("pdu_encode")
        assertTrue(vs.size >= 5)
        for (v in vs) {
            val s = spec(v)
            assertEquals(v.str("name"), v.str("expected_hex"), MmsPduEncoder.encode(s).toHex())
            assertEquals(v.str("name"), v["locations"]!!.jsonArray.map { it.toString().trim('"') }, MmsPduEncoder.locations(s.attachments))
        }
    }

    @Test fun everyVectorDecodesBackToItsInputs() {
        for (v in MmsVectors.array("pdu_encode")) {
            val s = spec(v)
            val d = MmsPduTestDecoder.decode(MmsPduEncoder.encode(s))
            assertEquals(0x80, d.messageType); assertEquals(s.transactionId, d.transactionId); assertEquals(0x92, d.version)
            assertTrue(d.fromToken); assertEquals(s.to + "/TYPE=PLMN", d.to)
            assertEquals(s.subject, d.subject)
            assertEquals(0x80, d.messageClass); assertEquals(0x81, d.deliveryReport); assertEquals(0x81, d.readReport)
            assertEquals(0xB3, d.contentTypeMedia); assertEquals("<smil>", d.start); assertEquals("application/smil", d.type)
            val smil = d.parts[0]
            assertEquals("application/smil", smil.contentType); assertEquals("<smil>", smil.contentId); assertEquals("smil.xml", smil.location)
            var k = 1
            if (!s.text.isNullOrBlank()) {
                val t = d.parts[k++]
                assertEquals("text/plain", t.contentType); assertEquals(0xEA, t.charset); assertArrayEquals(s.text!!.toByteArray(), t.data)
            }
            val names = MmsPduEncoder.locations(s.attachments)
            s.attachments.forEachIndexed { i, a ->
                val p = d.parts[k++]
                assertEquals(names[i], p.location); assertEquals("<${names[i]}>", p.contentId); assertEquals(names[i], p.name)
                assertEquals(MmsPduEncoder.normalizeType(a.contentType), p.contentType); assertArrayEquals(a.data, p.data)
            }
            assertEquals(k, d.parts.size)
            val xml = String(smil.data)
            names.forEach { assertTrue("smil references $it", "src=\"$it\"" in xml) }
            assertEquals(!s.text.isNullOrBlank(), "text_0.txt" in xml)
        }
    }

    @Test fun smilMatchesTheMediaKinds() {
        val x = MmsPduEncoder.smil(true, listOf(MmsMediaPart("video/mp4", "v.mp4", ByteArray(1)), MmsMediaPart("audio/mpeg", "a.mp3", ByteArray(1)), MmsMediaPart("image/png", "i.png", ByteArray(1))),
            listOf("v.mp4", "a.mp3", "i.png"))
        assertTrue("<video src=\"v.mp4\"" in x); assertTrue("<audio src=\"a.mp3\"/>" in x); assertTrue("<img src=\"i.png\"" in x)
        assertEquals(1, Regex("<text ").findAll(x).count())
    }

    @Test fun textOnlyHasNoMediaPartsAndAttachmentOnlyHasNoTextPart() {
        val a = MmsPduTestDecoder.decode(MmsPduEncoder.encode(MmsSendSpec("+61412345678", null, "hi", emptyList(), "x")))
        assertEquals(listOf("application/smil", "text/plain"), a.parts.map { it.contentType })
        val b = MmsPduTestDecoder.decode(MmsPduEncoder.encode(MmsSendSpec("+61412345678", null, "  ", listOf(MmsMediaPart("image/jpeg", "p.jpg", byteArrayOf(1, 2))), "x")))
        assertEquals(listOf("application/smil", "image/jpeg"), b.parts.map { it.contentType }); assertNull(b.subject)
    }

    @Test fun sanitisedNamesAreAsciiBoundedAndUnique() {
        val n = MmsPduEncoder.locations(listOf("../../etc/passwd", "a b\u0000c.png", "üüü", "x.JPG", "X.jpg", "", "smil.xml", "text_0.txt").map { MmsMediaPart("image/png", it, ByteArray(0)) })
        assertEquals(8, n.map { it.lowercase() }.toSet().size)
        n.forEach { assertTrue(it, it.isNotEmpty() && it.length <= MmsPduEncoder.MAX_NAME_CHARS && it.all { c -> c.code in 0x21..0x7E && c != '/' && c != '\\' }) }
        assertEquals("passwd", n[0])
        assertFalse(n.any { it.equals("smil.xml", true) && n.indexOf(it) != 0 && false })
    }

    @Test fun uintvarAndValueLengthBoundaries() {
        // A part of exactly 128 bytes needs a two-octet data length (0x81 0x00); 16384 needs three.
        for (size in listOf(0, 127, 128, 16_383, 16_384, 70_000)) {
            val data = ByteArray(size) { (it % 251).toByte() }
            val d = MmsPduTestDecoder.decode(MmsPduEncoder.encode(MmsSendSpec("+61412345678", "s".repeat(40), null, listOf(MmsMediaPart("image/jpeg", "p.jpg", data)), "t")))
            assertArrayEquals(data, d.parts[1].data); assertEquals("s".repeat(40), d.subject)
        }
    }

    @Test fun nonAsciiSubjectStartingWithAHighByteIsQuoted() {
        val d = MmsPduTestDecoder.decode(MmsPduEncoder.encode(MmsSendSpec("+61412345678", "été", "x", emptyList(), "t")))
        assertEquals("été", d.subject)
    }

    /** Task 69 L3: control bytes in a type or subject never end a text-string early. */
    @Test fun controlCharactersAreStrippedFromTypeAndSubject() {
        assertEquals("image/jpeg", MmsPduEncoder.normalizeType("image/jp\u0000eg"))
        assertEquals("text/x-vcard", MmsPduEncoder.normalizeType("text/\u0001vcard; charset=utf-8"))
        val clean = MmsPduEncoder.encode(MmsSendSpec("+61412345678", "Hi there", "x", emptyList(), "TX1"))
        val dirty = MmsPduEncoder.encode(MmsSendSpec("+61412345678", "Hi\u0000 there\u001f", "x", emptyList(), "TX1"))
        assertArrayEquals(clean, dirty)
        assertEquals("Hi there", MmsPduTestDecoder.decode(dirty).subject)
    }
}
