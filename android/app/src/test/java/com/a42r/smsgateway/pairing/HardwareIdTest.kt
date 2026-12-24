package com.a42r.smsgateway.pairing

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HardwareIdTest {
    @Test fun hashesTheVersionedPrefixAndAndroidId() {
        // sha256("smsgw-hw-v1:0123456789abcdef")
        assertEquals("9928924c23db7d5920211205a3c7c83e0f1be6a8a00bf09077a5216ef6b10669", HardwareId.compute("0123456789abcdef") { error("no fallback") })
    }

    @Test fun resultIs64LowercaseHex() {
        assertTrue(Regex("[0-9a-f]{64}").matches(HardwareId.compute("abc") { "x" }))
    }

    @Test fun unusableAndroidIdsUseTheInstallIdInstead() {
        val expected = "ac7dea90f374a17eb073987603e80bc969bb84812fbb75932711a2ca71b5bbd4"     // sha256("smsgw-hw-v1:" + "ab"*16)
        val install = "ab".repeat(16)
        for (bad in listOf(null, "", "  ", "9774d56d682e549c")) assertEquals("[$bad]", expected, HardwareId.compute(bad) { install })
    }

    @Test fun androidIdIsNotCalledFallbackWhenUsable() {
        var called = false
        HardwareId.compute("0123456789abcdef") { called = true; "x" }
        assertEquals(false, called)
    }
}
