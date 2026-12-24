package com.a42r.smsgateway.contacts

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactsJsonTest {
    @Test fun pageShapeMatchesTheServerContract() {
        val body = ContactsJson.page("sync-id-123456789012", 2, true, listOf(Contact("a", "Zoë", listOf(ContactNumber("0400", "mobile")))))
        val o = Json.parseToJsonElement(String(body, Charsets.UTF_8)).jsonObject
        assertEquals(setOf("sync_id", "seq", "final", "contacts"), o.keys)
        assertEquals("sync-id-123456789012", o["sync_id"]!!.jsonPrimitive.content); assertEquals("2", o["seq"]!!.jsonPrimitive.content)
        assertEquals("true", o["final"]!!.jsonPrimitive.content)
        val c = o["contacts"]!!.jsonArray.single().jsonObject
        assertEquals(setOf("id", "name", "numbers"), c.keys); assertEquals("Zoë", c["name"]!!.jsonPrimitive.content)
        assertEquals(setOf("number", "label"), c["numbers"]!!.jsonArray.single().jsonObject.keys)
    }

    @Test fun emptyPageIsAnEmptyArray() {
        val o = Json.parseToJsonElement(String(ContactsJson.page("s".repeat(22), 0, true, emptyList()))).jsonObject
        assertEquals(JsonArray(emptyList()), o["contacts"])
    }

    @Test fun sizeEstimateIsAtLeastTheRealBytes() {
        val cs = (1..50).map { Contact("id$it", "Name é $it", listOf(ContactNumber("0400 000 $it", "mobile"))) }
        val real = ContactsJson.page("s".repeat(22), 0, false, cs).size
        assertTrue(ContactsJson.OVERHEAD + cs.sumOf { ContactsJson.size(it) } >= real)
    }
}
