package com.a42r.smsgateway.mms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsKeyTest {
    @Test fun vectors() {
        for (v in MmsVectors.array("device_msg_id")) {
            assertEquals(v.str("name"), v.str("device_msg_id"), MmsKey.of(v.str("direction")!!, v.str("m_id"), v.str("provider_id")!!.toLong(), v.str("date_s")!!.toLong()))
            // the documented input string (the server's tests hash the same string)
            val h = java.security.MessageDigest.getInstance("SHA-256").digest(v.str("input")!!.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
            assertEquals(v.str("name"), v.str("device_msg_id"), h)
        }
    }

    @Test fun neverCollidesWithTheSmsKeySpaceAndDirectionMatters() {
        val a = MmsKey.of("in", "<m@x>", 1, 1); val b = MmsKey.of("out", "<m@x>", 1, 1)
        assertNotEquals(a, b); assertEquals(64, a.length); assertTrue(a.all { it in "0123456789abcdef" })
        assertNotEquals(a, com.a42r.smsgateway.sms.InboundKey.of("in", "<m@x>", 1, "", null))
    }

    @Test fun messageIdMakesProviderRenumberingIrrelevant() {
        assertEquals(MmsKey.of("in", "<m@x>", 1, 100), MmsKey.of("in", "<m@x>", 999, 5))
        assertNotEquals(MmsKey.of("in", null, 1, 100), MmsKey.of("in", null, 2, 100))
    }
}
