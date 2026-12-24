package com.a42r.smsgateway.sms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Real 3GPP SMS-STATUS-REPORT PDUs as the telephony stack hands them in the delivery intent's "pdu" extra (SMSC prefix included). */
class SmsStatusReportTest {
    private fun hex(s: String) = s.replace(" ", "").chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    // SMSC 07 91 <6 bytes> | 06 first octet (SMS-STATUS-REPORT) | 2A TP-MR | 0B 91 <6 bytes> recipient | SCTS(7) | DT(7) | TP-ST
    private fun pdu(st: String) = hex("07 91 68 31 08 20 05 F0  06 2A  0B 91 16 14 23 45 67 F8  52 11 42 71 05 80 40  52 11 42 71 85 80 40  $st")

    @Test fun deliveredStatusIsZero() { assertEquals(0x00, SmsStatusReport.status(pdu("00"))); assertEquals(DeliveryClass.DELIVERED, SmsStatusReport.classify(0x00)) }
    @Test fun smReplacedIsStillDelivered() = assertEquals(DeliveryClass.DELIVERED, SmsStatusReport.classify(SmsStatusReport.status(pdu("02"))!!))
    @Test fun temporaryErrorStillTryingIsPendingAndIgnored() {
        assertEquals(0x22, SmsStatusReport.status(pdu("22"))); assertEquals(DeliveryClass.PENDING, SmsStatusReport.classify(0x22))
        assertEquals(DeliveryClass.PENDING, SmsStatusReport.classify(0x20)); assertEquals(DeliveryClass.PENDING, SmsStatusReport.classify(0x3F))
    }
    @Test fun permanentFailureIsFailed() {
        assertEquals(0x46, SmsStatusReport.status(pdu("46")))
        assertEquals(DeliveryClass.FAILED, SmsStatusReport.classify(0x40)); assertEquals(DeliveryClass.FAILED, SmsStatusReport.classify(0x46))
    }
    @Test fun temporaryErrorSmscGaveUpIsFailed() { assertEquals(0x60, SmsStatusReport.status(pdu("60"))); assertEquals(DeliveryClass.FAILED, SmsStatusReport.classify(0x60)) }

    @Test fun emptySmscAndEvenDigitRecipient() {
        // SMSC length 0; recipient of 12 digits (6 bytes, no filler)
        val p = hex("00 06 07 0C 91 16 14 23 45 67 89  52 11 42 71 05 80 40  52 11 42 71 85 80 40  41")
        assertEquals(0x41, SmsStatusReport.status(p))
    }

    @Test fun truncatedOrGarbageGivesNull() {
        assertNull(SmsStatusReport.status(ByteArray(0)))
        assertNull(SmsStatusReport.status(hex("07 91 68 31")))
        assertNull(SmsStatusReport.status(pdu("00").copyOf(20)))
    }

    @Test fun nonStatusReportMtiGivesNull() {
        val p = pdu("00"); p[8] = 0x00        // first octet MTI = SMS-DELIVER
        assertNull(SmsStatusReport.status(p))
    }

    // ---- which status source is used (SmsResultReceiver) ----
    @Test fun frameworkStatusIsUsedFirstFor3gpp() {
        assertEquals(0x00, SmsStatusReport.tpStatus(pdu("46"), "3gpp") { _, _ -> 0x00 })
    }
    @Test fun ownReaderIsTheFallbackWhenTheFrameworkGivesNothingOrThrows() {
        assertEquals(0x46, SmsStatusReport.tpStatus(pdu("46"), "3gpp") { _, _ -> null })
        assertEquals(0x46, SmsStatusReport.tpStatus(pdu("46"), "3gpp") { _, _ -> throw RuntimeException("bad pdu") })
    }
    @Test fun cdma3gpp2StatusIsNeverMappedAsTpSt() {
        // 3GPP2 status codes use another encoding (error class in bits 8..9 etc): fall back to the result code alone.
        assertNull(SmsStatusReport.tpStatus(pdu("46"), "3gpp2") { _, _ -> 0x0002_0000 })
        assertNull(SmsStatusReport.tpStatus(pdu("00"), null) { _, _ -> 0 })
    }
}
