package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.contacts.ContactsThrottle.Decision
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactsThrottleTest {
    private val t0 = 100_000_000L

    @Test fun noHistoryRunsAtOnce() { assertEquals(Decision.Run, ContactsThrottle.decide(t0, emptyList())) }

    @Test fun withinTheMinimumGapDefersToTheEndOfIt() {
        assertEquals(Decision.Defer(45_000), ContactsThrottle.decide(t0, listOf(t0 - 15_000)))
        assertEquals(Decision.Run, ContactsThrottle.decide(t0, listOf(t0 - 60_000)))
    }

    @Test fun aPlannedTrailingRunCountsAtItsPlannedTime() {
        assertEquals(Decision.Defer(90_000), ContactsThrottle.decide(t0, listOf(t0 + 30_000)))
    }

    @Test fun hourlyCapDefersUntilTheOldestInTheWindowExpires() {
        val recent = (0 until ContactsThrottle.MAX_PER_HOUR).map { t0 - 3_000_000L + it * 100_000L }   // 8 runs, first 50 min ago
        assertEquals(Decision.Defer(600_000), ContactsThrottle.decide(t0, recent))
        assertEquals(Decision.Run, ContactsThrottle.decide(t0 + 600_000, recent))
    }

    @Test fun pruneDropsOldEntriesAndKeepsAtMostCapPlusOne() {
        val l = ContactsThrottle.prune(t0, listOf(t0 - 4_000_000L) + (1..20).map { t0 - it * 1_000L })
        assertEquals(ContactsThrottle.MAX_PER_HOUR + 1, l.size); assertTrue(l.all { it > t0 - ContactsThrottle.WINDOW_MS }); assertEquals(l.sorted(), l)
    }

    @Test fun capStaysUnderTheServersTwelveSnapshotsPerHour() { assertTrue(ContactsThrottle.MAX_PER_HOUR < 12) }
}
