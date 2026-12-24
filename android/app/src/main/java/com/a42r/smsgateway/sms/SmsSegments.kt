package com.a42r.smsgateway.sms

enum class SmsEncoding { GSM7, UCS2 }

data class SegmentCount(val encoding: SmsEncoding, val parts: Int, val units: Int)

/**
 * Pure estimate of how many SMS parts a text needs (what `SmsManager.divideMessage` will produce), used to refuse absurd texts
 * before asking the framework. GSM 03.38 default alphabet + extension table (escape pairs cost 2 septets), otherwise UCS-2
 * (UTF-16 code units; an emoji is a surrogate pair = 2 units). Single part: 160 septets / 70 units; concatenated: 153 / 67 per
 * part, never splitting an escape pair or a surrogate pair.
 */
object SmsSegments {
    private const val GSM_BASIC = "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    private const val GSM_EXT = "\u000C^{}\\[~]|€"

    fun count(text: String): SegmentCount {
        if (text.isEmpty()) return SegmentCount(SmsEncoding.GSM7, 0, 0)
        val gsm = text.all { it in GSM_BASIC || it in GSM_EXT }
        val sizes: List<Int> = if (gsm) text.map { if (it in GSM_EXT) 2 else 1 }
        else sizes16(text)
        val units = sizes.sum()
        val (single, multi) = if (gsm) 160 to 153 else 70 to 67
        val enc = if (gsm) SmsEncoding.GSM7 else SmsEncoding.UCS2
        if (units <= single) return SegmentCount(enc, 1, units)
        var parts = 1; var used = 0
        for (s in sizes) { if (used + s > multi) { parts++; used = 0 }; used += s }
        return SegmentCount(enc, parts, units)
    }

    /** One entry per character (a surrogate pair is a single entry of size 2). */
    private fun sizes16(text: String): List<Int> {
        val out = ArrayList<Int>(text.length); var i = 0
        while (i < text.length) {
            if (Character.isHighSurrogate(text[i]) && i + 1 < text.length && Character.isLowSurrogate(text[i + 1])) { out += 2; i += 2 } else { out += 1; i++ }
        }
        return out
    }
}
