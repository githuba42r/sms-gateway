package com.a42r.smsgateway.mms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsMapperTest {
    private val own = listOf("+61499999999")

    @Test fun onlyDownloadedMessagesAreStorable() {
        assertTrue(MmsMapper.isStorable(1, 132)); assertTrue(MmsMapper.isStorable(2, 128))
        assertFalse(MmsMapper.isStorable(1, 130))        // notification: not downloaded yet
        assertFalse(MmsMapper.isStorable(2, 132)); assertFalse(MmsMapper.isStorable(4, 128)); assertFalse(MmsMapper.isStorable(5, 128))
    }

    @Test fun providerDateIsSecondsAndTheKeyUsesThem() {
        val h = MmsHead(7, 1_700_000_000_000L, 1, "<id@x>")
        assertEquals(1_700_000_000_000L, h.dateMs)
        assertEquals(MmsKey.of("in", "<id@x>", 7, 1_700_000_000L), h.key)
        assertEquals("out", MmsHead(7, 0, 2, null).direction)
        assertEquals(MmsKey.of("out", null, 7, 1_700_000_000L), MmsHead(7, 1_700_000_000_000L, 2, null).key)
    }

    @Test fun inboundOneToOneTextAndImage() {
        val m = MmsMapper.assemble(mmsRow(5, 1_700_000_000, media = listOf(Triple(501L, "image/jpeg", "a.jpg")), subject = "Hi", subId = 3), own)
        assertEquals("in", m.direction); assertEquals("+61400000001", m.address); assertTrue(m.participants.isEmpty())   // our own number is dropped
        assertEquals("hi", m.body); assertEquals("Hi", m.subject); assertEquals(3, m.subId); assertEquals(1_700_000_000_000L, m.tsMs)
        assertEquals(listOf(StoredPart(501, "image/jpeg", "a.jpg")), m.parts)               // SMIL and the text part are not attachments
        assertEquals("<m5@x>", m.mmsMessageId); assertEquals(5, m.providerId)
    }

    @Test fun groupMessageListsTheOtherParticipantsWithoutUs() {
        val m = MmsMapper.assemble(mmsRow(5, 1, to = listOf("0499 999 999", "+61411111111", "+61422222222")), own)
        assertEquals("+61400000001", m.address); assertEquals(listOf("+61411111111", "+61422222222"), m.participants)
    }

    @Test fun sentMessageUsesTheRecipientsAndIgnoresTheInsertToken() {
        val m = MmsMapper.assemble(mmsRow(6, 2, box = 2, from = "insert-address-token", to = listOf("+61411111111", "+61422222222")), own)
        assertEquals("out", m.direction); assertEquals("+61411111111", m.address); assertEquals(listOf("+61422222222"), m.participants)
        assertEquals(MmsMapper.UNKNOWN_SENDER, MmsMapper.assemble(mmsRow(7, 2, from = null, to = emptyList()), own).address)
    }

    @Test fun textPartsJoinInOrderAndLongTextIsCutNotRefused() {
        val row = mmsRow(8, 1, text = "one").let { r -> r.copy(parts = r.parts + MmsPartMeta(900, 9, "text/plain; charset=utf-8", null, "two")) }
        assertEquals("one\ntwo", MmsMapper.assemble(row, own).body)
        val long = "x".repeat(6000)
        assertEquals(5000, MmsMapper.assemble(mmsRow(9, 1, text = long), own).body.length)
        assertEquals(4999, MmsMapper.truncate("x".repeat(4999) + "😀" + "y").length)       // never splits a surrogate pair
    }

    @Test fun attachmentsAreCappedAndKeepProviderOrder() {
        val media = (1..14).map { Triple(1000L + it, "image/png", "p$it.png") }
        val parts = MmsMapper.assemble(mmsRow(10, 1, media = media), own).parts
        assertEquals(MmsMapper.MAX_CONTENT_PARTS, parts.size); assertEquals(1001L, parts.first().id)
        assertTrue(MmsMapper.assemble(mmsRow(11, 1, text = null), own).parts.isEmpty())
    }

    @Test fun subjectIsDecodedFromTheProvidersIsoBytes() {
        val utf8 = String("Café ☕".toByteArray(Charsets.UTF_8), Charsets.ISO_8859_1)
        assertEquals("Café ☕", MmsMapper.decodeSubject(utf8, 106))
        assertEquals("plain", MmsMapper.decodeSubject("plain", 106)); assertEquals("plain", MmsMapper.decodeSubject("plain", null))
        assertEquals("café", MmsMapper.decodeSubject("café", 106))           // not valid UTF-8 as bytes: kept as is
        assertEquals("café", MmsMapper.decodeSubject("café", 4))
        assertNull(MmsMapper.decodeSubject("  ", 106)); assertNull(MmsMapper.decodeSubject(null, 106))
    }

    @Test fun subjectAndContentTypeStayWithinTheServersLimits() {
        // server: received subject <= 200 chars, part content_type <= 100 chars (else 422 and the whole MMS is parked)
        val m = MmsMapper.assemble(mmsRow(5, 1, media = listOf(Triple(501L, "image/" + "x".repeat(120), "a.bin"), Triple(502L, "IMAGE/PNG; name=a.png", "a.png")),
            subject = "s".repeat(250)), own)
        assertEquals(MmsMapper.MAX_SUBJECT_CHARS, m.subject!!.length)
        assertEquals(listOf("application/octet-stream", "image/png"), m.parts.map { it.contentType })
    }

    @Test fun sameNumberIgnoresFormattingAndCountryPrefix() {
        assertTrue(MmsMapper.sameNumber("+61 499 999 999", "0499999999")); assertTrue(MmsMapper.sameNumber("+61499999999", "61499999999"))
        assertFalse(MmsMapper.sameNumber("+61499999999", "+61499999998")); assertTrue(MmsMapper.sameNumber("ab@x.com", "AB@x.com"))
        assertFalse(MmsMapper.sameNumber("123", "456"))
    }

    @Test fun namesAreDisplayOnly() {
        assertEquals("evil.jpg", MmsMapper.cleanName("../../evil.jpg")); assertEquals("ab", MmsMapper.cleanName("a\u0000b"))
        assertEquals(100, MmsMapper.cleanName("x".repeat(300))!!.length); assertNull(MmsMapper.cleanName("  ")); assertNull(MmsMapper.cleanName(null))
    }
}
