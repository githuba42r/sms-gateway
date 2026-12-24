package com.a42r.smsgateway.contacts

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Rows are what the Phone data kind query returns (sorted by contact id). The names and numbers here are made up. */
class ListRows(private val rows: List<RawPhoneRow>) : PhoneRows {
    var consumed = 0; var closed = false
    private val it = rows.iterator()
    override fun next(): RawPhoneRow? = if (it.hasNext()) { consumed++; it.next() } else null
    override fun close() { closed = true }
}

fun row(contact: Long, number: String?, type: Int = 2, name: String? = "Ann Example", key: String? = "key$contact", label: String? = null) =
    RawPhoneRow(contact, key, name, number, type, label)

fun assemble(vararg rows: RawPhoneRow): List<Contact> = ContactAssembler(ListRows(rows.toList())).let { s -> buildList { while (s.hasNext()) add(s.next()) } }

class ContactAssemblerTest {
    @Test fun emptyAddressBookHasNoContacts() { assertEquals(emptyList<Contact>(), assemble()) }

    @Test fun groupsRowsOfOneContactAndMapsLabels() {
        val c = assemble(
            row(1, "0400 000 001", 2), row(1, "0400 000 002", 1), row(1, "0400 000 003", 3), row(1, "0400 000 004", 7),
            row(1, "0400 000 005", 0, label = "Boat"), row(2, "0400 000 006", 2, name = "Bob"),
        )
        assertEquals(2, c.size)
        assertEquals(listOf("mobile", "home", "work", "other", "Boat"), c[0].numbers.map { it.label })
        assertEquals("Ann Example", c[0].name); assertEquals("key1", c[0].id)
        assertEquals("Bob", c[1].name)
    }

    @Test fun otherKnownTypesHaveReadableLabelsAndUnknownIsOther() {
        assertEquals("work fax", ContactNormalizer.label(4, null)); assertEquals("home fax", ContactNormalizer.label(5, null))
        assertEquals("pager", ContactNormalizer.label(6, null)); assertEquals("main", ContactNormalizer.label(12, null))
        assertEquals("other", ContactNormalizer.label(999, null))
        assertEquals("other", ContactNormalizer.label(0, "  ")); assertEquals("other", ContactNormalizer.label(0, null))
    }

    @Test fun customLabelTrimmedAndCappedAt40() {
        assertEquals("Boat", ContactNormalizer.label(0, "  Boat "))
        assertEquals(40, ContactNormalizer.label(0, "x".repeat(90)).length)
    }

    @Test fun emptyNumbersSkippedAndContactWithoutNumbersDropped() {
        val c = assemble(row(1, null), row(1, "  "), row(1, ""), row(2, "0400 000 009"))
        assertEquals(listOf("key2"), c.map { it.id })
    }

    @Test fun identicalNumbersDedupedPerContactFirstLabelWins() {
        val c = assemble(row(1, "0400 000 001", 2), row(1, " 0400 000 001 ", 1), row(1, "0400 000 002", 1), row(2, "0400 000 001", 3))
        assertEquals(listOf(ContactNumber("0400 000 001", "mobile"), ContactNumber("0400 000 002", "home")), c[0].numbers)
        assertEquals(1, c[1].numbers.size)       // another contact may hold the same number
    }

    @Test fun capsAt20NumbersAndCountsTheDropped() {
        val stats = ReadStats()
        val rows = (1..25).map { row(1, "04000000%02d".format(it)) }
        val s = ContactAssembler(ListRows(rows), stats)
        assertEquals(20, s.next().numbers.size)
        assertEquals(5, stats.numbersCapped)
    }

    @Test fun numbersLongerThan40Skipped() {
        val c = assemble(row(1, "1".repeat(41)), row(1, "1".repeat(40)))
        assertEquals(listOf("1".repeat(40)), c.single().numbers.map { it.number })
    }

    @Test fun unicodeNamesKeptAndTruncatedAt200WithoutSplittingAPair() {
        assertEquals("Zoë Łukasz 山田太郎 😀", ContactNormalizer.name("Zoë Łukasz 山田太郎 😀"))
        val long = "a".repeat(199) + "😀😀"          // the emoji is one code point (two chars)
        val n = ContactNormalizer.name(long)
        assertEquals(200, n.codePointCount(0, n.length)); assertTrue(n.endsWith("😀")); assertFalse(Character.isHighSurrogate(n.last()))
        assertEquals("", ContactNormalizer.name(null))
    }

    @Test fun controlCharactersRemovedFromNameNumberAndLabel() {
        assertEquals("AnnBob", ContactNormalizer.name("Ann\u0000\nBob"))
        assertEquals("0400", ContactNormalizer.number("04\u000000")!!)
        assertEquals("ab", ContactNormalizer.label(0, "a\u0007b"))
    }

    @Test fun stableIdIsTheLookupKeyOrAHashWhenUnusable() {
        assertEquals("0r1-2A2C", ContactNormalizer.id("0r1-2A2C", 5))
        assertEquals("c5", ContactNormalizer.id(null, 5)); assertEquals("c5", ContactNormalizer.id("", 5))
        val long = "k".repeat(300)
        val h = ContactNormalizer.id(long, 5)
        assertTrue(h.length in 1..128); assertEquals(h, ContactNormalizer.id(long, 6)); assertTrue(h != ContactNormalizer.id("k".repeat(301), 5))
        assertTrue(ContactNormalizer.id("has space", 5).length <= 128 && !ContactNormalizer.id("has space", 5).contains(" "))
    }

    @Test fun readsLazilyOnlyAsFarAsNeeded() {
        val rows = ListRows((1L..10_000L).map { row(it, "04%08d".format(it)) })
        val s = ContactAssembler(rows)
        assertTrue(s.hasNext()); s.next()
        assertTrue("consumed ${rows.consumed}", rows.consumed <= 3)
    }

    @Test fun closeClosesTheCursor() {
        val rows = ListRows(emptyList()); ContactAssembler(rows).close(); assertTrue(rows.closed)
    }
}
