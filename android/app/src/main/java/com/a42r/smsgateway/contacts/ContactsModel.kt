package com.a42r.smsgateway.contacts

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.io.Closeable
import java.security.MessageDigest
import java.util.Base64

/**
 * What leaves the phone for the paired server (docs/api.md, `POST /api/v1/device/contacts`). Holds personal data: never log it,
 * never put it in a preference, a database or an exception message.
 */
data class ContactNumber(val number: String, val label: String)
data class Contact(val id: String, val name: String, val numbers: List<ContactNumber>)

/** One row of the Phone data kind query (CONTACT_ID, LOOKUP_KEY, DISPLAY_NAME_PRIMARY, NUMBER, TYPE, LABEL), sorted by contact id. */
data class RawPhoneRow(val contactId: Long, val lookupKey: String?, val displayName: String?, val number: String?, val type: Int, val customLabel: String?)

/** Rows in query order; [next] returns null at the end. */
interface PhoneRows : Closeable { fun next(): RawPhoneRow? }

/** Contacts one at a time, in a stable order (contact id). Closing it closes the cursor. */
interface ContactStream : Closeable { fun hasNext(): Boolean; fun next(): Contact }

interface ContactsReader {
    /** READ_CONTACTS is granted right now. */
    fun canRead(): Boolean
    /** Opens a fresh cursor. May throw [SecurityException] when the permission was revoked. */
    fun open(): ContactStream
}

/** Counts only: how many numbers were dropped by the 20-per-contact cap. */
class ReadStats { var numbersCapped = 0 }

object ContactNormalizer {
    const val MAX_NAME = 200
    const val MAX_NUMBER = 40
    const val MAX_LABEL = 40
    const val MAX_NUMBERS = 20
    const val MAX_ID = 128
    private val SAFE_ID = Regex("[A-Za-z0-9._~:+=@-]+")

    /**
     * The contact's stable id on the server: its LOOKUP_KEY. Unlike the numeric `_ID` it survives contact aggregation / re-sync
     * (Android documents it as the stable reference), so the server updates a contact in place instead of delete+insert. A key that
     * is missing, longer than 128 or has unusual characters becomes `h~` + the base64url SHA-256 of it (deterministic, 45 chars);
     * no key at all falls back to `c<_ID>`.
     */
    fun id(lookupKey: String?, contactId: Long): String {
        val k = lookupKey?.takeIf { it.isNotEmpty() } ?: return "c$contactId"
        if (k.length <= MAX_ID && SAFE_ID.matches(k)) return k
        return "h~" + Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(k.toByteArray()))
    }

    /** Control characters and lone surrogates are refused by the server: dropped here. */
    private fun clean(s: String): String {
        val out = StringBuilder(s.length)
        s.codePoints().forEach { cp ->
            val t = Character.getType(cp)
            if (t != Character.CONTROL.toInt() && t != Character.SURROGATE.toInt()) out.appendCodePoint(cp)
        }
        return out.toString()
    }

    private fun take(s: String, max: Int): String =
        if (s.codePointCount(0, s.length) <= max) s else s.substring(0, s.offsetByCodePoints(0, max))

    fun name(raw: String?): String = take(clean(raw.orEmpty()).trim(), MAX_NAME)

    /** null = skip (empty, or longer than 40 characters). The number is sent as typed: the server normalises it. */
    fun number(raw: String?): String? {
        val n = clean(raw.orEmpty()).trim()
        if (n.isEmpty() || n.codePointCount(0, n.length) > MAX_NUMBER) return null
        return n
    }

    /** ContactsContract.CommonDataKinds.Phone type codes (the constants are fixed by the platform). */
    fun label(type: Int, custom: String?): String = when (type) {
        1 -> "home"; 2 -> "mobile"; 3 -> "work"; 4 -> "work fax"; 5 -> "home fax"; 6 -> "pager"; 7 -> "other"
        8 -> "callback"; 9 -> "car"; 10 -> "company main"; 11 -> "isdn"; 12 -> "main"; 13 -> "other fax"; 14 -> "radio"
        15 -> "telex"; 16 -> "tty tdd"; 17 -> "work mobile"; 18 -> "work pager"; 19 -> "assistant"; 20 -> "mms"
        0 -> take(clean(custom.orEmpty()).trim(), MAX_LABEL).ifEmpty { "other" }
        else -> "other"
    }
}

/**
 * Groups the sorted phone rows into contacts, one at a time (one look-ahead row: nothing else is held). Contacts left with no usable
 * number are skipped. Per contact: empty and over-long numbers skipped, identical numbers (after trimming) kept once, at most 20.
 */
class ContactAssembler(private val rows: PhoneRows, private val stats: ReadStats = ReadStats()) : ContactStream {
    private var ahead: RawPhoneRow? = null
    private var started = false
    private var ready: Contact? = null

    private fun peek(): RawPhoneRow? { if (!started) { started = true; ahead = rows.next() }; return ahead }
    private fun advance() { ahead = rows.next() }

    private fun assemble(): Contact? {
        while (true) {
            val first = peek() ?: return null
            val numbers = LinkedHashMap<String, String>()
            var capped = 0
            var cur: RawPhoneRow? = first
            while (cur != null && cur.contactId == first.contactId) {
                val n = ContactNormalizer.number(cur.number)
                if (n != null && n !in numbers) {
                    if (numbers.size < ContactNormalizer.MAX_NUMBERS) numbers[n] = ContactNormalizer.label(cur.type, cur.customLabel) else capped++
                }
                advance(); cur = ahead
            }
            stats.numbersCapped += capped
            if (numbers.isNotEmpty()) return Contact(ContactNormalizer.id(first.lookupKey, first.contactId), ContactNormalizer.name(first.displayName),
                numbers.map { ContactNumber(it.key, it.value) })
        }
    }

    override fun hasNext(): Boolean { if (ready == null) ready = assemble(); return ready != null }
    override fun next(): Contact { if (!hasNext()) throw NoSuchElementException(); return ready!!.also { ready = null } }
    override fun close() { rows.close() }
}

/** The JSON body of one upload page, and a size estimate used to keep a page under 1 MB. */
object ContactsJson {
    /** Bytes of everything except the contacts (sync_id, seq, final, braces); generous. */
    const val OVERHEAD = 256

    fun contact(c: Contact): JsonObject = JsonObject(mapOf(
        "id" to JsonPrimitive(c.id), "name" to JsonPrimitive(c.name),
        "numbers" to JsonArray(c.numbers.map { JsonObject(mapOf("number" to JsonPrimitive(it.number), "label" to JsonPrimitive(it.label))) }),
    ))

    /** Serialized size plus the separating comma. */
    fun size(c: Contact): Int = contact(c).toString().toByteArray(Charsets.UTF_8).size + 1

    fun page(syncId: String, seq: Int, final: Boolean, contacts: List<Contact>): ByteArray = JsonObject(mapOf(
        "sync_id" to JsonPrimitive(syncId), "seq" to JsonPrimitive(seq), "final" to JsonPrimitive(final),
        "contacts" to JsonArray(contacts.map { contact(it) }),
    )).toString().toByteArray(Charsets.UTF_8)
}
