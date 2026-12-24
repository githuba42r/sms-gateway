package com.a42r.smsgateway.sms

import org.junit.Assert.assertEquals
import org.junit.Test

class SmsSegmentsTest {
    private fun c(t: String) = SmsSegments.count(t)

    @Test fun gsm7SingleUpTo160() { assertEquals(Pair(SmsEncoding.GSM7, 1), c("a".repeat(160)).let { it.encoding to it.parts }) }
    @Test fun gsm7SplitsAt153PerPart() { assertEquals(2, c("a".repeat(161)).parts); assertEquals(2, c("a".repeat(306)).parts); assertEquals(3, c("a".repeat(307)).parts) }
    @Test fun extensionCharsCostTwoSeptets() {
        assertEquals(1, c("{".repeat(80)).parts)       // 80 * 2 = 160
        assertEquals(2, c("{".repeat(81)).parts)
        assertEquals(1, c("€".repeat(80)).parts)
    }
    @Test fun extensionPairIsNeverSplitAcrossParts() {
        // 152 + { + 152 = 306 septets would be exactly 2 parts if an escape pair could be split; it cannot, so the pair moves: 3 parts
        assertEquals(3, c("a".repeat(152) + "{" + "a".repeat(152)).parts)
    }
    @Test fun gsm7AccentedLettersStayGsm() { assertEquals(SmsEncoding.GSM7, c("Café £5 ¿Qué? Ünü").encoding) }

    @Test fun emojiForcesUcs2() = assertEquals(SmsEncoding.UCS2, c("hi 😀").encoding)
    @Test fun ucs2SingleUpTo70Units() {
        assertEquals(1, c("你".repeat(70)).parts); assertEquals(2, c("你".repeat(71)).parts)
    }
    @Test fun emojiIsTwoUnits() {
        assertEquals(1, c("😀".repeat(35)).parts)     // 70 units
        assertEquals(2, c("😀".repeat(36)).parts)     // 72 units -> 67 per part
    }
    @Test fun ucs2SplitsAt67AndNeverSplitsASurrogatePair() {
        assertEquals(2, c("a你".repeat(40)).parts)      // 80 units: > 70, <= 134
        assertEquals(1, c("你".repeat(70)).parts); assertEquals(2, c("你".repeat(71)).parts)
        assertEquals(2, c("你".repeat(134)).parts); assertEquals(3, c("你".repeat(135)).parts)
        // 66 + emoji(2) + 66 = 134 units would be exactly 2 parts if a surrogate pair could be split; it cannot: 3 parts
        assertEquals(3, c("你".repeat(66) + "😀" + "你".repeat(66)).parts)
    }
    @Test fun emptyTextIsZeroParts() = assertEquals(0, c("").parts)
    @Test fun longEmojiMessageExceedsTwelveParts() { assertEquals(true, c("😀".repeat(400)).parts > 12) }
    @Test fun unitsReported() { assertEquals(3, c("abc").units); assertEquals(4, c("ab€").units) }
}
