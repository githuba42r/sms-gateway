package com.a42r.smsgateway.contacts

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 59: the changes answer and the result body, against the shared vectors in docs/test-vectors-contacts-apply.json. */
class ContactChangesTest {
    private val v = applyVectors()

    @Test fun parsesTheSharedChangesVector() {
        val page = ContactChangesJson.parse(v["changes_response"].toString())!!
        assertNull(page.nextCursor)
        assertEquals(listOf(ChangeOp.Add, ChangeOp.Update, ChangeOp.Delete), page.changes.map { it.op })
        val add = page.changes[0]
        assertEquals("5d1f0c7e9a3b4c2d8e6f1a0b9c8d7e6f", add.id); assertNull(add.key); assertEquals("a1b2c3d4e5f60718293a4b5c6d7e8f90", add.clientId)
        assertEquals("Neil New", add.name); assertEquals("met at the fair", add.notes); assertEquals(listOf(ContactNumber("+61412345678", "mobile")), add.numbers)
        val upd = page.changes[1]
        assertEquals("lookup-key-17", upd.key); assertNull(upd.clientId); assertEquals(listOf(ContactNumber("+61412345671", "work")), upd.numbers)
        val del = page.changes[2]
        assertEquals("lookup-key-23", del.key); assertEquals("", del.name); assertTrue(del.numbers.isEmpty())
    }

    @Test fun resultBodyMatchesTheSharedRequestVector() {
        val results = listOf(
            ContactChangeResult.applied("5d1f0c7e9a3b4c2d8e6f1a0b9c8d7e6f", "lookup-key-90"),
            ContactChangeResult.applied("6e2a1d8f0b4c5d3e9f7a2b1c0d9e8f70"),
            ContactChangeResult.rejected("7f3b2e9a1c5d6e4f0a8b3c2d1e0f9a81", "no_permission"),
        )
        assertEquals(v["result_request"], Json.parseToJsonElement(String(ContactChangesJson.results(results))))
    }

    @Test fun nextCursorIsKeptAndGarbageIsNotAPage() {
        assertEquals("42", ContactChangesJson.parse("""{"changes":[],"next_cursor":"42"}""")!!.nextCursor)
        assertNull(ContactChangesJson.parse("not json")); assertNull(ContactChangesJson.parse("""{"nope":1}"""))
    }

    @Test fun unknownOpIsKeptSoItCanBeAnswered_andAChangeWithoutIdIsSkipped() {
        val p = ContactChangesJson.parse("""{"changes":[{"id":"a","op":"merge"},{"op":"add"},{"id":"","op":"add"}],"next_cursor":null}""")!!
        assertEquals(listOf(ChangeOp.Unknown), p.changes.map { it.op })
    }

    @Test fun contentIsCleanedAndCapped() {
        val nums = (1..30).joinToString(",") { """{"number":"+6140000%04d","label":"mobile"}""".format(it) }
        val p = ContactChangesJson.parse("""{"changes":[{"id":"a","op":"update","key":"k","name":"A\u0007B","notes":"${"x".repeat(5000)}",
            "numbers":[$nums,{"number":"","label":"x"},{"number":"+61400000001","label":"dup"}]}]}""".trimIndent())!!
        val c = p.changes.single()
        assertEquals("AB", c.name); assertEquals(ContactNormalizer.MAX_NUMBERS, c.numbers.size); assertEquals(ContactChangesJson.MAX_NOTES, c.notes.length)
    }

    @Test fun reasonOutsideTheServersPatternBecomesError() {
        val o = Json.parseToJsonElement(String(ContactChangesJson.results(listOf(ContactChangeResult.failed("a", "Bad Reason!"))))).jsonObject
        assertEquals("error", (o["results"]!!.jsonArray[0].jsonObject["reason"] as kotlinx.serialization.json.JsonPrimitive).content)
    }

    @Test fun labelsMapToPlatformTypes_customOtherwise() {
        assertEquals(2, PhoneLabels.type("mobile")); assertEquals(3, PhoneLabels.type(" Work ")); assertEquals(12, PhoneLabels.type("main"))
        assertNull(PhoneLabels.type("my sister")); assertNotNull(PhoneLabels.type("other"))
        // every label the snapshot can send maps back to its own type code
        for (t in 1..20) assertEquals(t, PhoneLabels.type(ContactNormalizer.label(t, null)))
    }

    @Test fun theSharedVectorIsAnObject() { assertTrue(v is JsonObject) }
}
