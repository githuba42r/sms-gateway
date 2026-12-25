package com.a42r.smsgateway.contacts

/**
 * The address-book side of applying web edits, split so the logic is JVM-testable: [ContactOpBuilder] turns a change into abstract
 * [ProviderOp]s, [ContactsBook] is the port the Android implementation ([AndroidContactsBook]) fills with ContactsContract batch
 * operations. Nothing here logs or stores content.
 */
sealed interface ProviderOp {
    /** A new raw contact (always the first op of an add). [sourceId] is the marker that ties it to the server's client id. */
    data class InsertRaw(val accountType: String?, val accountName: String?, val sourceId: String) : ProviderOp
    /** A data row on the raw contact created by the [InsertRaw] of the same batch, or on an existing raw contact. */
    data class InsertData(val raw: Target, val mimetype: String, val values: Map<String, Any>) : ProviderOp
    data class UpdateData(val dataId: Long, val values: Map<String, Any>) : ProviderOp
    data class DeleteData(val dataId: Long) : ProviderOp
    data class DeleteRaw(val rawContactId: Long) : ProviderOp

    sealed interface Target {
        object New : Target
        data class Existing(val rawContactId: Long) : Target
    }
}

data class RawRef(val id: Long, val accountType: String?, val accountName: String?)
data class DataRowRef(val id: Long, val rawContactId: Long, val mimetype: String)

/** What the lookup key resolves to right now: the aggregate contact's raw contacts and their data rows (ids only, no content). */
data class ContactHandle(val rawContacts: List<RawRef>, val rows: List<DataRowRef>)

/** What a snapshot key names right now. Only [Found] may be changed or deleted. */
sealed interface KeyLookup {
    data class Found(val handle: ContactHandle) : KeyLookup
    /** No contact by that key: an update is `failed`/`not_found`, a delete is already done. */
    object Gone : KeyLookup
    /**
     * The key resolves, but to a contact whose OWN key is now a different one: Android's lookup falls back to the raw-contact or
     * display-name segments when the id hint fails, so a contact that was merged, split, or deleted and re-created with the same name
     * can be returned for a stale key. Never touched (`failed`/`stale_key`): the server gets a fresh snapshot.
     */
    object Stale : KeyLookup
}

/** The provider queries the key check needs (ids and lookup keys only), so [ContactKeyResolver] is JVM-testable with a fake provider. */
interface ContactIndex {
    /** `Contacts.lookupContact`: the contact id the platform resolves [lookupKey] to (it may guess), or null. */
    fun lookup(lookupKey: String): Long?
    fun exists(contactId: Long): Boolean
    /** The contact's current LOOKUP_KEY (null if it has none or is gone). */
    fun lookupKeyOf(contactId: Long): String?
    /** Every contact's (id, LOOKUP_KEY), for the hashed `h~` key form. */
    fun all(): Sequence<Pair<Long, String?>>
}

/** Resolves a snapshot key ([ContactNormalizer.id] form) to a contact id, and accepts it only if that contact's key IS the key. */
object ContactKeyResolver {
    sealed interface Result { data class Id(val contactId: Long) : Result; object Gone : Result; object Stale : Result }

    /** The `c<_ID>` fallback form (a contact without a lookup key): aggregate `_ID`s are not stable across re-aggregation. */
    fun isIdForm(key: String) = key.length in 2..19 && key[0] == 'c' && key.substring(1).all { it in '0'..'9' }

    fun resolve(key: String, index: ContactIndex): Result {
        val id = when {
            isIdForm(key) -> key.substring(1).toLongOrNull()?.takeIf { index.exists(it) }
            key.startsWith("h~") -> index.all().firstOrNull { (id, k) -> ContactNormalizer.id(k, id) == key }?.first
            else -> index.lookup(key)
        } ?: return Result.Gone
        if (!index.exists(id)) return Result.Gone
        return if (ContactNormalizer.id(index.lookupKeyOf(id), id) == key) Result.Id(id) else Result.Stale
    }
}

/** Where a raw contact's account landed, as a coarse non-personal category (never the account NAME, which can be an e-mail). */
object AccountCategory {
    fun of(accountType: String?): String = when (accountType) {
        null, "" -> "none"
        "vnd.sec.contact.phone" -> "samsung_phone"
        "com.google" -> "google"
        "com.android.localphone", "com.android.local" -> "local"
        else -> "other"
    }
}

interface ContactsBook {
    /** WRITE_CONTACTS and READ_CONTACTS are both granted right now (finding a contact needs the read permission). */
    fun canEdit(): Boolean
    /** The contact the key (a snapshot contact id) names, only if its current key is exactly [key] (see [KeyLookup]). May throw [SecurityException]. */
    fun resolve(key: String): KeyLookup
    /**
     * The lookup key of the live contact this app created for [clientId], or null (the crash check before an add, and the replay of an
     * applied add). Matched by the `SOURCE_ID` marker whatever account the provider stored the contact under.
     */
    fun findByClientId(clientId: String): String?
    /** Runs the ops as ONE atomic provider batch. Returns the lookup key of the contact an [ProviderOp.InsertRaw] created, else null. */
    fun execute(ops: List<ProviderOp>): String?
}

/** Provider constants spelled out (they are fixed by the platform), so the builder needs no Android classes. */
object DataKinds {
    const val NAME = "vnd.android.cursor.item/name"
    const val PHONE = "vnd.android.cursor.item/phone_v2"
    const val NOTE = "vnd.android.cursor.item/note"
    const val DATA1 = "data1"; const val DATA2 = "data2"; const val DATA3 = "data3"
    const val TYPE_CUSTOM = 0
}

/**
 * Where new contacts go: the local, unsynced "Phone" account (null account type and name). A contact made in the web app is
 * thereby never pushed into the user's Google (or any other) account, and is found again by its [sourceId] marker.
 */
object ContactOpBuilder {
    const val SOURCE_PREFIX = "a42r:"
    fun sourceId(clientId: String) = (SOURCE_PREFIX + clientId).take(ContactNormalizer.MAX_ID)

    fun add(c: ContactChange, clientId: String): List<ProviderOp> {
        val new = ProviderOp.Target.New
        return buildList {
            add(ProviderOp.InsertRaw(null, null, sourceId(clientId)))
            if (c.name.isNotEmpty()) add(nameRow(new, c.name))
            c.numbers.forEach { add(phoneRow(new, it)) }
            if (c.notes.isNotEmpty()) add(noteRow(new, c.notes))
        }
    }

    /**
     * Replaces the name, ALL phone numbers and the note; every other kind of row (e-mail, photo, address, ...) is left alone.
     * Name and note: an existing row is updated (or removed when the new value is empty); with none, one is added to the primary raw
     * contact. Phones: every phone row of the aggregate is removed and the new numbers are added to the primary raw contact.
     */
    fun update(c: ContactChange, h: ContactHandle): List<ProviderOp> {
        val primary = primary(h)
        val target = ProviderOp.Target.Existing(primary)
        return buildList {
            scalar(h, DataKinds.NAME, c.name, target, ::nameRow)
            h.rows.filter { it.mimetype == DataKinds.PHONE }.forEach { add(ProviderOp.DeleteData(it.id)) }
            c.numbers.forEach { add(phoneRow(target, it)) }
            scalar(h, DataKinds.NOTE, c.notes, target, ::noteRow)
        }
    }

    private fun MutableList<ProviderOp>.scalar(h: ContactHandle, mime: String, value: String, target: ProviderOp.Target, row: (ProviderOp.Target, String) -> ProviderOp.InsertData) {
        val existing = h.rows.filter { it.mimetype == mime }
        if (existing.isEmpty()) { if (value.isNotEmpty()) add(row(target, value)); return }
        existing.forEach { if (value.isEmpty()) add(ProviderOp.DeleteData(it.id)) else add(ProviderOp.UpdateData(it.id, mapOf(DataKinds.DATA1 to value))) }
    }

    /** Deletes exactly the raw contacts the lookup key resolved to: nothing else. */
    fun delete(h: ContactHandle): List<ProviderOp> = h.rawContacts.map { ProviderOp.DeleteRaw(it.id) }

    /** The raw contact that already holds the name, else the lowest id: the one the aggregate takes its identity from. */
    internal fun primary(h: ContactHandle): Long {
        val withName = h.rows.filter { it.mimetype == DataKinds.NAME }.map { it.rawContactId }.toSet()
        return h.rawContacts.map { it.id }.sorted().let { ids -> ids.firstOrNull { it in withName } ?: ids.first() }
    }

    private fun nameRow(t: ProviderOp.Target, name: String) = ProviderOp.InsertData(t, DataKinds.NAME, mapOf(DataKinds.DATA1 to name))
    private fun noteRow(t: ProviderOp.Target, note: String) = ProviderOp.InsertData(t, DataKinds.NOTE, mapOf(DataKinds.DATA1 to note))
    private fun phoneRow(t: ProviderOp.Target, n: ContactNumber): ProviderOp.InsertData {
        val type = PhoneLabels.type(n.label)
        val values = HashMap<String, Any>()
        values[DataKinds.DATA1] = n.number
        values[DataKinds.DATA2] = type ?: DataKinds.TYPE_CUSTOM
        if (type == null && n.label.isNotBlank()) values[DataKinds.DATA3] = n.label
        return ProviderOp.InsertData(t, DataKinds.PHONE, values)
    }
}
