package com.a42r.smsgateway.ui

import com.a42r.smsgateway.pairing.PairingError
import com.a42r.smsgateway.pairing.PairingFailure
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The words of the pairing screen's errors (the PairViewModel itself needs the Android graph: see the task-73 report). */
class PairErrorsTest {
    private fun d(e: PairingError, msg: String = "m", retry: Int? = null) = PairErrors.describe(PairingFailure(e, msg, retryAfterS = retry))

    @Test fun everyErrorHasWordsAndNoneIsBlank() {
        for (e in PairingError.values()) assertTrue("$e", d(e).isNotBlank())
    }

    @Test fun rateLimitRoundsUpToMinutesOrAsksToWait() {
        assertEquals("Too many attempts. Try again in about 2 minute(s).", d(PairingError.RateLimited, retry = 61))
        assertEquals("Too many attempts. Wait a while and try again.", d(PairingError.RateLimited))
    }

    @Test fun detailIsShownForPayloadAndFcmFailures() {
        assertTrue(d(PairingError.InvalidPayload, "bad pk").contains("bad pk"))
        assertTrue(d(PairingError.FcmFailed, "net down").contains("net down"))
    }

    @Test fun aNonPairingExceptionUsesItsMessageOrTheDefault() {
        assertEquals("boom", PairErrors.describe(IllegalStateException("boom")))
        assertEquals("Pairing failed.", PairErrors.describe(RuntimeException()))
    }
}
