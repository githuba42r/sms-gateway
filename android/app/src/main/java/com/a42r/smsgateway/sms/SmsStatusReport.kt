package com.a42r.smsgateway.sms

enum class DeliveryClass { DELIVERED, PENDING, FAILED }

/**
 * Minimal 3GPP TS 23.040 SMS-STATUS-REPORT reader for the delivery intent's `pdu` extra (SMSC prefix included).
 * The receiver asks the framework (`SmsMessage.createFromPdu(pdu, format).status`) first; this parser is the JVM-testable
 * fallback and the reference for the classification.
 */
object SmsStatusReport {
    /** TP-ST (status) octet, or null if [pdu] is not a well-formed status report. */
    fun status(pdu: ByteArray): Int? {
        if (pdu.isEmpty()) return null
        var i = 1 + (pdu[0].toInt() and 0xff)                        // SMSC length octet + SMSC address
        if (i >= pdu.size) return null
        val first = pdu[i++].toInt() and 0xff
        if (first and 0x03 != 0x02) return null                      // TP-MTI 10 = SMS-STATUS-REPORT
        i++                                                          // TP-MR
        val raDigits = pdu.getOrNull(i++)?.toInt()?.and(0xff) ?: return null
        i += 1 + (raDigits + 1) / 2                                  // TOA + address digits
        i += 14                                                      // TP-SCTS + TP-DT
        return pdu.getOrNull(i)?.toInt()?.and(0xff)
    }

    /**
     * The TP-ST to use for a delivery intent: only for `format == "3gpp"` (GSM/UMTS/LTE). 3GPP2 (CDMA) status codes use a different
     * encoding and are never mapped as TP-ST (null: the result code alone decides). [framework] is `SmsMessage.createFromPdu(pdu, format).status`,
     * tried first; our own reader is the fallback when it gives nothing or throws.
     */
    fun tpStatus(pdu: ByteArray, format: String?, framework: (ByteArray, String) -> Int?): Int? {
        if (format != "3gpp") return null
        val f = try { framework(pdu, format) } catch (e: Exception) { null }
        return f ?: status(pdu)
    }

    /** < 0x20 delivered (or replaced), 0x20..0x3F temporary error, SC still trying (ignore), >= 0x40 permanent / gave up. */
    fun classify(status: Int): DeliveryClass = when {
        status < 0x20 -> DeliveryClass.DELIVERED
        status < 0x40 -> DeliveryClass.PENDING
        else -> DeliveryClass.FAILED
    }
}
