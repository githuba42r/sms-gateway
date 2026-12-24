package com.a42r.smsgateway.sms

import com.a42r.smsgateway.memKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class SendLimiterTest {
    private var t = 1_800_000_000L
    private val kv = memKv()
    private val codes = mapOf("AU" to "61", "GB" to "44", "US" to "1")
    private fun limiter(prefixes: List<String> = listOf("+1900", "+449", "+6119", "+611900")) = SendLimiter(kv, prefixes, codes) { t }
    private val ok = LimitVerdict.Allowed
    private val au = "+61412345678"

    @Test fun defaultsAre60PerHour300PerDayPremiumOnCountryOff() {
        val c = limiter().config
        assertEquals(LimitConfig(perHour = 60, perDay = 300, premiumDeny = true, simCountryOnly = false), c)
    }

    @Test fun hourLimitBlocksThe61stAndRollsOver() {
        val l = limiter()
        repeat(60) { assertEquals(ok, l.reserve(au, 1, null)); t += 10 }       // 600 s
        assertEquals(LimitVerdict.Denied("hour"), l.reserve(au, 1, null))
        t += 3000                                                             // the first send is now > 1 h old
        assertEquals(ok, l.reserve(au, 1, null))
    }

    @Test fun dayLimitBlocksThe301stAndRollsOver() {
        val l = limiter(); l.config = l.config.copy(perHour = 1000)
        repeat(300) { assertEquals(ok, l.reserve(au, 1, null)); t += 100 }     // 30 000 s, under a day
        assertEquals(LimitVerdict.Denied("day"), l.reserve(au, 1, null))
        t += 60_000
        assertEquals(ok, l.reserve(au, 1, null))
    }

    @Test fun deniedAttemptsDoNotConsumeQuota() {
        val l = limiter()
        repeat(5) { assertEquals(LimitVerdict.Denied("premium"), l.reserve("+19005551234", 1, null)) }
        assertEquals(0, l.usage().hour)
    }

    @Test fun countersSurviveANewInstanceSameStore() {
        limiter().apply { repeat(60) { reserve(au, 1, null) } }
        assertEquals(LimitVerdict.Denied("hour"), limiter().reserve(au, 1, null))
    }

    @Test fun configIsConfigurableAndPersisted() {
        limiter().apply { config = LimitConfig(perHour = 2, perDay = 3, premiumDeny = true, simCountryOnly = false) }
        val l = limiter()
        assertEquals(2, l.config.perHour)
        assertEquals(ok, l.reserve(au, 1, null)); assertEquals(ok, l.reserve(au, 1, null))
        assertEquals(LimitVerdict.Denied("hour"), l.reserve(au, 1, null))
    }

    @Test fun configIsClamped() {
        val l = limiter(); l.config = LimitConfig(perHour = 0, perDay = 999_999, premiumDeny = true, simCountryOnly = false)
        assertEquals(1, l.config.perHour); assertEquals(SendLimiter.MAX_PER_DAY_SETTING, l.config.perDay)
    }

    @Test fun maxTwelvePartsPerMessage() {
        val l = limiter()
        assertEquals(ok, l.reserve(au, 12, null)); assertEquals(LimitVerdict.Denied("parts"), l.reserve(au, 13, null))
        assertEquals(12, SendLimiter.MAX_PARTS)
    }

    @Test fun premiumPrefixesDeniedByDefault() {
        val l = limiter()
        for (n in listOf("+19005551234", "+449091234567", "+6119001234", "+611900123456", "+61190012345"))
            assertEquals(n, LimitVerdict.Denied("premium"), l.reserve(n, 1, null))
        assertEquals(ok, l.reserve("+6141234567".replace("+6141", "+61412"), 1, null))     // not 19xx
        assertEquals(ok, l.reserve("+441234567890", 1, null))
    }

    @Test fun premiumDenyCanBeSwitchedOff() {
        val l = limiter(); l.config = l.config.copy(premiumDeny = false)
        assertEquals(ok, l.reserve("+19005551234", 1, null))
    }

    @Test fun countryAllowListIsOffByDefault() { assertEquals(ok, limiter().reserve("+14155550100", 1, "au")) }

    @Test fun countryAllowListOnlyAllowsTheSimCountry() {
        val l = limiter(); l.config = l.config.copy(simCountryOnly = true)
        assertEquals(ok, l.reserve(au, 1, "au"))
        assertEquals(LimitVerdict.Denied("country"), l.reserve("+441234567890", 1, "au"))
        assertEquals(ok, l.reserve("+441234567890", 1, "GB"))
    }

    @Test fun countryAllowListFailsClosedWhenSimCountryUnknown() {
        val l = limiter(); l.config = l.config.copy(simCountryOnly = true)
        assertEquals(LimitVerdict.Denied("country_unknown"), l.reserve(au, 1, null))
        assertEquals(LimitVerdict.Denied("country_unknown"), l.reserve(au, 1, "zz"))
    }

    @Test fun failedCounterWriteFailsClosed() {
        val broken = object : com.a42r.smsgateway.data.KeyValueStore by kv { override fun put(key: String, value: String) = false }
        assertEquals(LimitVerdict.Denied("store"), SendLimiter(broken, emptyList(), codes) { t }.reserve(au, 1, null))
    }

    // ---- resources ----
    private fun res(n: String) = (File("src/main/res/raw/$n").takeIf { it.exists() } ?: File("app/src/main/res/raw/$n")).readText()

    @Test fun premiumPrefixResourceContainsTheRequiredPrefixesAndIsWellFormed() {
        val p = SendLimiter.parsePrefixes(res("premium_prefixes.txt"))
        for (r in listOf("+1900", "+449", "+6119")) assertTrue(r, r in p)
        assertTrue(p.any { "+61190012345".startsWith(it) })                       // 1900 is covered by +61 19
        assertFalse("+34 80 would block Spanish freephone 800", "+3480" in p)
        assertTrue(p.size >= 10)
        assertTrue(p.all { Regex("\\+[0-9]{2,8}").matches(it) })
    }

    @Test fun parsePrefixesIgnoresCommentsAndSpaces() {
        assertEquals(listOf("+1900", "+449"), SendLimiter.parsePrefixes("# c\n+1 900   # US\n\n+44 9\n"))
    }

    @Test fun callingCodeResourceCoversCommonCountries() {
        val m = SendLimiter.parseCallingCodes(res("country_calling_codes.txt"))
        assertEquals("61", m["AU"]); assertEquals("44", m["GB"]); assertEquals("1", m["US"]); assertEquals("64", m["NZ"]); assertFalse(m.containsKey("ZZ"))
    }

    @Test fun premiumResourceCoversTheReviewAdditionsWithoutBlockingFreephone() {
        val l = SendLimiter(kv, SendLimiter.parsePrefixes(res("premium_prefixes.txt")), codes) { t }
        for (n in listOf("+34901123456", "+34905123456", "+34907123456", "+34803123456", "+34806123456", "+34807123456",
            "+491801234567", "+870773123456", "+31909123456", "+19005551234"))
            assertEquals(n, LimitVerdict.Denied("premium"), l.reserve(n, 1, null))
        for (n in listOf("+34800123456", "+34900123456", "+34612345678", "+4930123456", "+31201234567", "+61412345678"))
            assertEquals(n, LimitVerdict.Allowed, l.reserve(n, 1, null))
    }

    @Test fun saveConfigReportsAFailedWrite() {
        assertTrue(limiter().saveConfig(LimitConfig(perHour = 5)))
        val failing = SendLimiter(object : com.a42r.smsgateway.data.KeyValueStore by kv { override fun put(key: String, value: String) = false }, listOf(), codes) { t }
        assertFalse(failing.saveConfig(LimitConfig(perHour = 5)))
    }

    @Test fun unavailableStoreIsReported() {
        assertTrue(limiter().available)
        assertFalse(SendLimiter(object : com.a42r.smsgateway.data.KeyValueStore by kv { override val available = false }, listOf(), codes) { t }.available)
    }
}
