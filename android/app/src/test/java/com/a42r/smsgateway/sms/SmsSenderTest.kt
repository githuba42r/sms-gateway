package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.memKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SmsSenderTest {
    private val ledger = JobLedger(memKv()) { 1_800_000_000L }
    private val gw = FakeSmsGateway()
    private val limiter = testLimiter()
    private val sender = SmsSender(gw, ledger, limiter)

    @Test fun markerIsPersistedBeforeSmsManagerIsCalled() {
        var seen: String? = null
        gw.onSend = { seen = ledger.get("job-1")?.phase }
        val out = sender.send(job())
        assertEquals(SendOutcome.Dispatched(1), out)
        assertEquals("STARTED", seen)
        assertEquals("DISPATCHED", ledger.get("job-1")!!.phase)
    }

    @Test fun multipartDividedAndPassedWithSubscription() {
        gw.partsPerText = { listOf("a", "b", "c") }
        assertEquals(SendOutcome.Dispatched(3), sender.send(job(text = "long")))
        assertEquals(listOf<Any?>("job-1", 2, "+61412345678", listOf("a", "b", "c")), gw.calls.single())
        assertEquals(3, ledger.get("job-1")!!.total)
    }

    @Test fun nullSubscriptionPassedThroughForDefault() {
        sender.send(job(sim = null)); assertEquals(null, gw.calls.single()[1])
    }

    @Test fun emptyOrBlankTextRejectedWithoutSending() {
        for (t in listOf("", "   ")) {
            val s = SmsSender(FakeSmsGateway().also { it.onSend = { error("must not send") } }, JobLedger(memKv()) { 0 }, testLimiter())
            assertEquals(SendOutcome.Rejected("empty_text"), s.send(job(text = t)))
        }
    }

    @Test fun nonE164Rejected() {
        for (n in listOf("0412345678", "+0412345678", "61412345678", "+61 412 345 678", "+6141234", "+614123456789012345", "", "+61abc")) {
            assertEquals(n, SendOutcome.Rejected("invalid_number"), sender.send(job(id = "j$n", to = n)))
        }
        assertTrue(gw.calls.isEmpty())
        assertEquals("failed", ledger.get("j0412345678")!!.desired)
    }

    @Test fun permissionDeniedRejectedAndRecordedFailed() {
        gw.permission = false
        assertEquals(SendOutcome.Rejected("permission_denied"), sender.send(job()))
        assertTrue(gw.calls.isEmpty())
        assertEquals("permission_denied", ledger.get("job-1")!!.reason)
    }

    @Test fun existingMarkerNeverResends() {
        sender.send(job())
        assertEquals(SendOutcome.AlreadyStarted, sender.send(job()))
        assertEquals(1, gw.calls.size)
    }

    @Test fun markerFromDeadProcessBlocksResend() {
        ledger.start("job-1", 1, 1_800_000_120L)         // process died right after the marker
        assertEquals(SendOutcome.AlreadyStarted, sender.send(job()))
        assertTrue(gw.calls.isEmpty())
    }

    @Test fun smsManagerExceptionBecomesFailedNeverRetried() {
        gw.throwOnSend = IllegalStateException("boom text +61412345678")
        assertEquals(SendOutcome.Failed("send_exception"), sender.send(job()))
        assertEquals("failed", ledger.get("job-1")!!.desired)
        assertEquals(SendOutcome.AlreadyStarted, sender.send(job()))
        assertEquals(1, gw.calls.size)
    }

    @Test fun securityExceptionMapsToPermissionDenied() {
        gw.throwOnSend = SecurityException("no")
        assertEquals(SendOutcome.Failed("permission_denied"), sender.send(job()))
    }

    @Test fun moreThanTwelvePartsIsALimitAndNothingIsSent() {
        gw.partsPerText = { List(13) { "x" } }
        assertEquals(SendOutcome.LimitExceeded("parts"), sender.send(job()))
        assertTrue(gw.calls.isEmpty())
        assertEquals("limit_exceeded", ledger.get("job-1")!!.reason); assertEquals("failed", ledger.get("job-1")!!.desired)
    }

    @Test fun hugeTextIsStoppedByTheEstimateBeforeSmsManagerIsAskedToDivide() {
        assertEquals(SendOutcome.LimitExceeded("parts"), sender.send(job(text = "\uD83D\uDE00".repeat(400))))
        assertTrue(gw.divideSubs.isEmpty())
    }

    @Test fun premiumNumberIsALimitFailure() {
        assertEquals(SendOutcome.LimitExceeded("premium"), sender.send(job(to = "+19005551234")))
        assertTrue(gw.calls.isEmpty()); assertEquals("limit_exceeded", ledger.get("job-1")!!.reason)
    }

    @Test fun hourlyLimitIsALimitFailureNotConsumedByRejectedJobs() {
        limiter.config = limiter.config.copy(perHour = 2)
        assertEquals(SendOutcome.Dispatched(1), sender.send(job("a"))); assertEquals(SendOutcome.Dispatched(1), sender.send(job("b")))
        assertEquals(SendOutcome.LimitExceeded("hour"), sender.send(job("c")))
        assertEquals(2, gw.calls.size)
    }

    @Test fun countryAllowListUsesTheJobsSimCountry() {
        limiter.config = limiter.config.copy(simCountryOnly = true); gw.countryIso = "au"
        assertEquals(SendOutcome.LimitExceeded("country"), sender.send(job(to = "+441234567890")))
        assertEquals(SendOutcome.Dispatched(1), sender.send(job("ok", to = "+61412345678")))
    }

    @Test fun unknownSubscriptionIdIsRejectedWithoutSending() {
        gw.validSubscriptions = setOf(1, 2)
        assertEquals(SendOutcome.Rejected("invalid_subscription"), sender.send(job(sim = 9)))
        assertTrue(gw.calls.isEmpty()); assertTrue(gw.divideSubs.isEmpty())
    }

    @Test fun divideUsesTheJobsSubscription() {
        sender.send(job(sim = 2)); assertEquals(listOf<Int?>(2), gw.divideSubs)
    }

    @Test fun failedMarkerCommitMeansNothingIsSent() {
        val failing = object : com.a42r.smsgateway.data.KeyValueStore by memKv() { override fun put(key: String, value: String) = false }
        val s = SmsSender(gw, JobLedger(failing) { 1_800_000_000L }, testLimiter())
        assertEquals(SendOutcome.StorageFailed, s.send(job()))
        assertTrue(gw.calls.isEmpty())
    }

    @Test fun resultCodeReasons() {
        assertEquals("generic_failure", SmsResultCodes.reason(1)); assertEquals("radio_off", SmsResultCodes.reason(2))
        assertEquals("no_service", SmsResultCodes.reason(4)); assertEquals("carrier_limit_exceeded", SmsResultCodes.reason(5))
        assertEquals("short_code_not_allowed", SmsResultCodes.reason(7))
        assertEquals("error_999", SmsResultCodes.reason(999))
    }
}
