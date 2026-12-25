package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.contacts.ContactKeyResolver.Result
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 69 H3: a stale lookup key is never "resolved" to some other contact. A fake provider with Android's guessing lookup. */
class ContactKeyResolverTest {
    /** contacts: id -> current LOOKUP_KEY. [guesses]: what `lookupContact` returns for a key (it falls back to name/raw segments). */
    private class FakeIndex(val contacts: MutableMap<Long, String?>, val guesses: Map<String, Long> = emptyMap()) : ContactIndex {
        override fun lookup(lookupKey: String): Long? = contacts.entries.firstOrNull { it.value == lookupKey }?.key ?: guesses[lookupKey]
        override fun exists(contactId: Long) = contactId in contacts
        override fun lookupKeyOf(contactId: Long) = contacts[contactId]
        override fun all() = contacts.entries.map { it.key to it.value }.asSequence()
    }

    @Test fun anExactKeyResolves() {
        assertEquals(Result.Id(7), ContactKeyResolver.resolve("0r7-ABC", FakeIndex(mutableMapOf(7L to "0r7-ABC"))))
    }

    @Test fun aKeyThatAndroidGuessesOntoAnotherContactIsStale() {
        // "Alex" was deleted and re-created: the old key's name segment now finds the NEW contact, whose key differs.
        val idx = FakeIndex(mutableMapOf(9L to "0r9-NEWALEX"), guesses = mapOf("0r7-OLDALEX" to 9L))
        assertEquals(Result.Stale, ContactKeyResolver.resolve("0r7-OLDALEX", idx))
    }

    @Test fun aMergedAggregateWhoseKeyChangedIsStale() {
        val idx = FakeIndex(mutableMapOf(7L to "0r7-A.0r8-G"), guesses = mapOf("0r7-A" to 7L))
        assertEquals(Result.Stale, ContactKeyResolver.resolve("0r7-A", idx))
    }

    @Test fun nothingMatchingIsGone() {
        assertEquals(Result.Gone, ContactKeyResolver.resolve("0r7-ABC", FakeIndex(mutableMapOf(1L to "x"))))
    }

    @Test fun theIdFormMustStillHaveNoLookupKey() {
        assertEquals(Result.Id(5), ContactKeyResolver.resolve("c5", FakeIndex(mutableMapOf(5L to null))))
        assertEquals(Result.Stale, ContactKeyResolver.resolve("c5", FakeIndex(mutableMapOf(5L to "0r5-OTHER"))))   // _ID reused / re-aggregated
        assertEquals(Result.Gone, ContactKeyResolver.resolve("c5", FakeIndex(mutableMapOf(6L to null))))
        assertEquals(Result.Gone, ContactKeyResolver.resolve("c99999999999999999", FakeIndex(mutableMapOf())))
    }

    @Test fun theHashedFormMatchesOnlyTheSameKey() {
        val long = "k".repeat(200)
        val key = ContactNormalizer.id(long, 3)
        assertTrue(key.startsWith("h~"))
        assertEquals(Result.Id(3), ContactKeyResolver.resolve(key, FakeIndex(mutableMapOf(3L to long, 4L to "other"))))
        assertEquals(Result.Gone, ContactKeyResolver.resolve(key, FakeIndex(mutableMapOf(3L to long + "x"))))
    }

    @Test fun idFormDetection() {
        assertTrue(ContactKeyResolver.isIdForm("c12")); assertFalse(ContactKeyResolver.isIdForm("c")); assertFalse(ContactKeyResolver.isIdForm("c1a"))
        assertFalse(ContactKeyResolver.isIdForm("0r1-c1")); assertFalse(ContactKeyResolver.isIdForm("c" + "1".repeat(19)))
    }

    @Test fun accountCategoriesNeverCarryTheAccountName() {
        assertEquals("none", AccountCategory.of(null)); assertEquals("samsung_phone", AccountCategory.of("vnd.sec.contact.phone"))
        assertEquals("google", AccountCategory.of("com.google")); assertEquals("other", AccountCategory.of("com.whatsapp"))
    }
}
