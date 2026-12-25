package com.a42r.smsgateway.contacts

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject

/**
 * Contact edits made in the web app (docs/api.md, `GET /api/v1/device/contacts/changes`). Personal data: never log it, never store
 * it (only [ContactsApplyStore] keeps change ids and states, never content).
 */
enum class ChangeOp { Add, Update, Delete, Unknown }

data class ContactChange(
    val id: String,
    val op: ChangeOp,
    /** The phone's contact lookup key (the id the snapshot upload sends); null for an add. */
    val key: String?,
    /** The server's id of a contact to be created (add only). */
    val clientId: String?,
    val name: String,
    val numbers: List<ContactNumber>,
    val notes: String,
)

data class ContactChangesPage(val changes: List<ContactChange>, val nextCursor: String?)

/** One answer for `POST /api/v1/device/contacts/changes/result`. */
data class ContactChangeResult(val id: String, val state: State, val newLookupKey: String? = null, val reason: String? = null) {
    enum class State(val wire: String) { Applied("applied"), Failed("failed"), Rejected("rejected") }

    companion object {
        fun applied(id: String, newLookupKey: String? = null) = ContactChangeResult(id, State.Applied, newLookupKey)
        fun failed(id: String, reason: String) = ContactChangeResult(id, State.Failed, reason = reason)
        fun rejected(id: String, reason: String) = ContactChangeResult(id, State.Rejected, reason = reason)
    }
}

object ContactChangesJson {
    /** Changes per request (the server's maximum) and per result batch. */
    const val PAGE_LIMIT = 100
    const val MAX_NOTES = 4_000
    const val MAX_CHANGE_ID = 64
    private val REASON = Regex("[a-z0-9_]{1,64}")

    /** Null = the body is not a changes answer at all (the caller treats it as a transient server problem). */
    fun parse(text: String): ContactChangesPage? = try {
        val o = Json.parseToJsonElement(text).jsonObject
        val arr = o["changes"] as? JsonArray ?: return null
        val changes = ArrayList<ContactChange>(arr.size)
        for (e in arr) { change(e as? JsonObject ?: continue)?.let { changes += it } }
        val cursor = (o["next_cursor"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.takeIf { it.isNotEmpty() && it.length <= 64 }
        ContactChangesPage(changes, cursor)
    } catch (e: Exception) { null }

    private fun str(o: JsonObject, k: String): String? = (o[k] as? JsonPrimitive)?.takeIf { it.isString }?.content

    /** A change without a usable id cannot be answered and is skipped; everything else is cleaned and capped. */
    private fun change(o: JsonObject): ContactChange? {
        val id = str(o, "id")?.takeIf { it.isNotEmpty() && it.length <= MAX_CHANGE_ID } ?: return null
        val op = when (str(o, "op")) { "add" -> ChangeOp.Add; "update" -> ChangeOp.Update; "delete" -> ChangeOp.Delete; else -> ChangeOp.Unknown }
        val numbers = LinkedHashMap<String, String>()
        (o["numbers"] as? JsonArray)?.forEach { n ->
            val no = n as? JsonObject ?: return@forEach
            val num = ContactNormalizer.number(str(no, "number")) ?: return@forEach
            if (num !in numbers && numbers.size < ContactNormalizer.MAX_NUMBERS) numbers[num] = ContactNormalizer.name(str(no, "label")).take(ContactNormalizer.MAX_LABEL)
        }
        return ContactChange(
            id = id, op = op,
            key = str(o, "key")?.takeIf { it.isNotEmpty() && it.length <= 512 },
            clientId = str(o, "client_id")?.takeIf { it.isNotEmpty() && it.length <= 128 },
            name = ContactNormalizer.name(str(o, "name")),
            numbers = numbers.map { ContactNumber(it.key, it.value) },
            notes = str(o, "notes").orEmpty().filter { it == '\n' || !it.isISOControl() }.trim().take(MAX_NOTES),
        )
    }

    /** The body of one result batch. A reason that does not match the server's `[a-z0-9_]{1,64}` is replaced by `error`. */
    fun results(results: List<ContactChangeResult>): ByteArray = JsonObject(mapOf("results" to JsonArray(results.map { r ->
        JsonObject(buildMap {
            put("id", JsonPrimitive(r.id)); put("state", JsonPrimitive(r.state.wire))
            r.newLookupKey?.let { put("new_lookup_key", JsonPrimitive(it)) }
            r.reason?.let { put("reason", JsonPrimitive(if (REASON.matches(it)) it else "error")) }
        })
    }))).toString().toByteArray(Charsets.UTF_8)
}

/** The server's free-text phone label to the platform's phone type code (the inverse of [ContactNormalizer.label]); null = custom. */
object PhoneLabels {
    private val TYPES = mapOf(
        "home" to 1, "mobile" to 2, "work" to 3, "work fax" to 4, "home fax" to 5, "pager" to 6, "other" to 7, "callback" to 8, "car" to 9,
        "company main" to 10, "isdn" to 11, "main" to 12, "other fax" to 13, "radio" to 14, "telex" to 15, "tty tdd" to 16,
        "work mobile" to 17, "work pager" to 18, "assistant" to 19, "mms" to 20,
    )
    fun type(label: String): Int? = TYPES[label.trim().lowercase()]
}
