package com.a42r.smsgateway.work

import androidx.work.ExistingWorkPolicy
import androidx.work.WorkInfo.State
import org.junit.Assert.assertEquals
import org.junit.Test

class ReportPolicyTest {
    @Test fun idleOrBackingOffIsReplacedSoAFreshResultIsNotDelayed() {
        assertEquals(ExistingWorkPolicy.REPLACE, ReportPolicy.choose(emptyList(), lookupFailed = false))
        assertEquals(ExistingWorkPolicy.REPLACE, ReportPolicy.choose(listOf(State.ENQUEUED), lookupFailed = false))
        assertEquals(ExistingWorkPolicy.REPLACE, ReportPolicy.choose(listOf(State.SUCCEEDED), lookupFailed = false))
    }
    @Test fun runningGetsExactlyOneFollowUpSoNoRequestIsMissed() {
        assertEquals(ExistingWorkPolicy.APPEND_OR_REPLACE, ReportPolicy.choose(listOf(State.RUNNING), lookupFailed = false))
        assertEquals(ExistingWorkPolicy.KEEP, ReportPolicy.choose(listOf(State.RUNNING, State.BLOCKED), lookupFailed = false))
    }
    @Test fun aFailedLookupAppendsInsteadOfAssumingRunning() {
        assertEquals(ExistingWorkPolicy.APPEND_OR_REPLACE, ReportPolicy.choose(emptyList(), lookupFailed = true))
    }
}
