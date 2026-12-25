package com.a42r.smsgateway.contacts

import android.Manifest
import android.content.ContentProviderOperation
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.BaseColumns
import android.provider.ContactsContract
import android.provider.ContactsContract.Contacts
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import android.util.Log
import androidx.core.content.ContextCompat

/**
 * The system address book as a [ContactsBook]: one atomic `applyBatch` per change, ContactsContract only.
 * New contacts go to the local, unsynced account (null type and name) with `SOURCE_ID = a42r:<client id>` as the marker that makes an
 * add idempotent, and with automatic aggregation switched off for that raw contact so it never merges into (and so never drags a
 * later delete onto) one of the user's own contacts. Ids returned are in the snapshot's form ([ContactNormalizer.id]).
 */
class AndroidContactsBook(private val context: Context) : ContactsBook {
    private val cr get() = context.contentResolver

    private fun has(p: String) = ContextCompat.checkSelfPermission(context, p) == PackageManager.PERMISSION_GRANTED
    override fun canEdit() = has(Manifest.permission.WRITE_CONTACTS) && has(Manifest.permission.READ_CONTACTS)

    override fun resolve(key: String): KeyLookup = when (val r = ContactKeyResolver.resolve(key, index)) {
        ContactKeyResolver.Result.Gone -> KeyLookup.Gone
        ContactKeyResolver.Result.Stale -> KeyLookup.Stale
        is ContactKeyResolver.Result.Id -> KeyLookup.Found(handle(r.contactId))
    }

    private fun handle(contactId: Long): ContactHandle {
        val raws = ArrayList<RawRef>()
        cr.query(RawContacts.CONTENT_URI, arrayOf(RawContacts._ID, RawContacts.ACCOUNT_TYPE, RawContacts.ACCOUNT_NAME),
            "${RawContacts.CONTACT_ID}=? AND ${RawContacts.DELETED}=0", arrayOf(contactId.toString()), null)?.use { c ->
            while (c.moveToNext()) raws += RawRef(c.getLong(0), c.getString(1), c.getString(2))
        }
        val rows = ArrayList<DataRowRef>()
        cr.query(Data.CONTENT_URI, arrayOf(Data._ID, Data.RAW_CONTACT_ID, Data.MIMETYPE), "${Data.CONTACT_ID}=?", arrayOf(contactId.toString()), null)?.use { c ->
            while (c.moveToNext()) {
                val mime = c.getString(2) ?: continue
                if (mime == DataKinds.NAME || mime == DataKinds.PHONE || mime == DataKinds.NOTE) rows += DataRowRef(c.getLong(0), c.getLong(1), mime)
            }
        }
        return ContactHandle(raws, rows)
    }

    /** The provider side of [ContactKeyResolver]: ids and lookup keys only. */
    private val index = object : ContactIndex {
        override fun lookup(lookupKey: String): Long? = try {
            Contacts.lookupContact(cr, Uri.withAppendedPath(Contacts.CONTENT_LOOKUP_URI, Uri.encode(lookupKey)))?.let { ContentUris.parseId(it) }
        } catch (e: IllegalArgumentException) { null }

        override fun exists(contactId: Long): Boolean =
            cr.query(Contacts.CONTENT_URI, arrayOf(Contacts._ID), "${Contacts._ID}=?", arrayOf(contactId.toString()), null)?.use { it.moveToFirst() } ?: false

        override fun lookupKeyOf(contactId: Long): String? =
            cr.query(Contacts.CONTENT_URI, arrayOf(Contacts.LOOKUP_KEY), "${Contacts._ID}=?", arrayOf(contactId.toString()), null)
                ?.use { c -> if (c.moveToFirst()) c.getString(0) else null }

        override fun all(): Sequence<Pair<Long, String?>> {
            val out = ArrayList<Pair<Long, String?>>()
            cr.query(Contacts.CONTENT_URI, arrayOf(Contacts._ID, Contacts.LOOKUP_KEY), null, null, null)?.use { c ->
                while (c.moveToNext()) out += c.getLong(0) to c.getString(1)
            }
            return out.asSequence()
        }
    }

    /**
     * The SOURCE_ID marker alone, whatever the account: a null-account insert may be stored under a local account (Samsung's
     * `vnd.sec.contact.phone`, the Android 15+ default account for new contacts). The marker (`a42r:` + a random server id) is ours.
     */
    override fun findByClientId(clientId: String): String? {
        val (contactId, type) = cr.query(RawContacts.CONTENT_URI, arrayOf(RawContacts.CONTACT_ID, RawContacts.ACCOUNT_TYPE),
            "${RawContacts.SOURCE_ID}=? AND ${RawContacts.DELETED}=0",
            arrayOf(ContactOpBuilder.sourceId(clientId)), "${RawContacts._ID} ASC")?.use { c ->
            if (c.moveToFirst() && !c.isNull(0)) c.getLong(0) to c.getString(1) else null
        } ?: return null
        Log.d(TAG, "contact marker found account=${AccountCategory.of(type)}")       // debug builds only (stripped by R8 in release)
        return keyOf(contactId)
    }

    private fun keyOf(contactId: Long): String? =
        cr.query(Contacts.CONTENT_URI, arrayOf(Contacts.LOOKUP_KEY), "${Contacts._ID}=?", arrayOf(contactId.toString()), null)
            ?.use { c -> if (c.moveToFirst()) ContactNormalizer.id(c.getString(0), contactId) else null }

    private companion object { const val TAG = "GwContactsBook" }

    override fun execute(ops: List<ProviderOp>): String? {
        if (ops.isEmpty()) return null
        var rawIndex = -1
        val batch = ArrayList<ContentProviderOperation>(ops.size)
        for (op in ops) {
            when (op) {
                is ProviderOp.InsertRaw -> {
                    rawIndex = batch.size
                    batch += ContentProviderOperation.newInsert(RawContacts.CONTENT_URI)
                        .withValue(RawContacts.ACCOUNT_TYPE, op.accountType).withValue(RawContacts.ACCOUNT_NAME, op.accountName)
                        .withValue(RawContacts.SOURCE_ID, op.sourceId)
                        .withValue(RawContacts.AGGREGATION_MODE, RawContacts.AGGREGATION_MODE_DISABLED).build()
                }
                is ProviderOp.InsertData -> {
                    val b = ContentProviderOperation.newInsert(Data.CONTENT_URI)
                    when (val t = op.raw) {
                        ProviderOp.Target.New -> b.withValueBackReference(Data.RAW_CONTACT_ID, rawIndex)
                        is ProviderOp.Target.Existing -> b.withValue(Data.RAW_CONTACT_ID, t.rawContactId)
                    }
                    b.withValue(Data.MIMETYPE, op.mimetype); op.values.forEach { (k, v) -> b.withValue(k, v) }
                    batch += b.build()
                }
                is ProviderOp.UpdateData -> batch += ContentProviderOperation.newUpdate(Data.CONTENT_URI)
                    .withSelection("${BaseColumns._ID}=?", arrayOf(op.dataId.toString())).withValues(android.content.ContentValues().also { cv ->
                        op.values.forEach { (k, v) -> cv.put(k, v.toString()) } }).build()
                is ProviderOp.DeleteData -> batch += ContentProviderOperation.newDelete(Data.CONTENT_URI)
                    .withSelection("${BaseColumns._ID}=?", arrayOf(op.dataId.toString())).build()
                is ProviderOp.DeleteRaw -> batch += ContentProviderOperation.newDelete(RawContacts.CONTENT_URI)
                    .withSelection("${BaseColumns._ID}=?", arrayOf(op.rawContactId.toString())).build()
            }
        }
        val results = cr.applyBatch(ContactsContract.AUTHORITY, batch)
        if (rawIndex < 0) return null
        val rawId = ContentUris.parseId(results[rawIndex].uri ?: return null)
        val (contactId, type) = cr.query(ContentUris.withAppendedId(RawContacts.CONTENT_URI, rawId), arrayOf(RawContacts.CONTACT_ID, RawContacts.ACCOUNT_TYPE), null, null, null)
            ?.use { c -> if (c.moveToFirst() && !c.isNull(0)) c.getLong(0) to c.getString(1) else null } ?: return null
        // Where the provider really stored it (S25 check C1/C2); a category, never the account name. Debug builds only.
        Log.d(TAG, "contact created account=${AccountCategory.of(type)}")
        return keyOf(contactId)
    }
}
