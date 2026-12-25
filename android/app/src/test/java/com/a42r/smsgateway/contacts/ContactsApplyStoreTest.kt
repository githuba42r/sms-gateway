package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.data.MemoryKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactsApplyStoreTest {
    private val kv = MemoryKv()
    private var t = 1_000L
    private val s = ContactsApplyStore(kv) { t }

    @Test fun ledgerRoundTripsAndIsForgottenOnAcknowledge() {
        s.record("a", ContactChangeResult.State.Failed, "not_found"); s.record("b", ContactChangeResult.State.Applied, null)
        assertEquals(LedgerEntry(ContactChangeResult.State.Failed, "not_found", 1_000), s.entry("a"))
        assertNull(s.entry("b")!!.reason)
        s.acknowledged(listOf("a")); assertNull(s.entry("a")); assertNotNull(s.entry("b"))
    }

    @Test fun ledgerIsBoundedByCountAndByTheServersExpiry() {
        repeat(ContactsApplyStore.MAX_ENTRIES + 20) { t++; s.record("id$it", ContactChangeResult.State.Applied, null) }
        assertEquals(ContactsApplyStore.MAX_ENTRIES, s.ledgerSize()); assertNull(s.entry("id0")); assertNotNull(s.entry("id${ContactsApplyStore.MAX_ENTRIES + 19}"))
        t += ContactsApplyStore.EXPIRY_MS + 10; s.record("fresh", ContactChangeResult.State.Applied, null)
        assertEquals(1, s.ledgerSize())
    }

    @Test fun everyWipeThatClearsContactsStateClearsTheLedgerAndTheStatus() {
        s.record("a", ContactChangeResult.State.Applied, null); s.recordRun(2, null); s.lastCheckMs = 5
        ContactsSyncStore(kv).clear()
        assertNull(s.entry("a")); assertNull(s.status()); assertNull(s.lastCheckMs); assertTrue(kv.keys().isEmpty())
    }

    @Test fun statusKeepsTheTimeOfTheLastApplyAcrossEmptyRuns() {
        s.recordRun(2, null); t = 2_000; s.recordRun(0, "network")
        assertEquals(ContactsApplyStatus(2, 1_000, 2_000, "network"), s.status())
    }
}
