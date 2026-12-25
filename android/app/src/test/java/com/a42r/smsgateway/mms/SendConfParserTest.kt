package com.a42r.smsgateway.mms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SendConfParserTest {
    @Test fun vectors() {
        for (v in MmsVectors.array("send_conf")) {
            val r = SendConfParser.parse(v.str("hex")!!.hexBytes())
            if (v.str("malformed") == "true") { assertEquals(v.str("name"), SendConf.Malformed, r); continue }
            r as SendConf.Parsed
            assertEquals(v.str("name"), v.int("status"), r.status)
            assertEquals(v.str("name"), v.str("ok") == "true", r.ok)
            assertEquals(v.str("name"), v.str("message_id"), r.messageId)
        }
    }

    @Test fun nullAndGarbageNeverThrow() {
        assertEquals(SendConf.Malformed, SendConfParser.parse(null))
        assertEquals(SendConf.Malformed, SendConfParser.parse(ByteArray(1) { 0x8C.toByte() }))
        val rnd = java.util.Random(7)
        repeat(2_000) { SendConfParser.parse(ByteArray(rnd.nextInt(40)) { rnd.nextInt(256).toByte() }) }
    }

    @Test fun everyTruncationOfAGoodPduIsHandled() {
        val good = "8c8198543100" + "8d92" + "9280" + "8b6d6d73632d69642d31323300"
        val bytes = good.hexBytes()
        assertTrue((SendConfParser.parse(bytes) as SendConf.Parsed).ok)
        for (n in 0..bytes.size) SendConfParser.parse(bytes.copyOf(n))                      // never throws
        assertEquals(SendConf.Malformed, SendConfParser.parse(bytes.copyOf(bytes.size - 2)))    // Message-ID cut before its NUL
        assertNull((SendConfParser.parse(bytes.copyOf(bytes.size - 14)) as? SendConf.Parsed)?.messageId)
    }

    @Test fun unknownHeadersAreSkippedByTheirValueForm() {
        // Date (long integer: length 4 + 4 octets), X-Mms-Priority (short integer), then the status and a text header.
        val r = SendConfParser.parse(("8c81" + "985400" + "8504" + "65000000" + "8f81" + "9280" + "8b696400").hexBytes()) as SendConf.Parsed
        assertEquals(128, r.status); assertEquals("id", r.messageId); assertEquals("T", r.transactionId)
        // A value-length of 31 followed by a uintvar length is skipped too.
        val long = "8c81" + "851f" + "05" + "6162636465" + "9280"
        assertEquals(128, (SendConfParser.parse(long.hexBytes()) as SendConf.Parsed).status)
    }
}
