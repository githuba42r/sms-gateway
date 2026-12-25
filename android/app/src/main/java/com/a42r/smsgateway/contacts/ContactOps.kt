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

interface ContactsBook {
    /** WRITE_CONTACTS and READ_CONTACTS are both granted right now (finding a contact needs the read permission). */
    fun canEdit(): Boolean
    /** The contact the key (a snapshot contact id) names, or null when it is gone. May throw [SecurityException]. */
    fun find(key: String): ContactHandle?
    /** The lookup key of the live contact this app created for [clientId], or null (the crash check before an add). */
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
