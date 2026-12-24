package com.a42r.smsgateway.contacts

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.database.Cursor
import android.provider.ContactsContract.CommonDataKinds.Phone
import androidx.core.content.ContextCompat

/**
 * Reads the system address book through ContentResolver (Phone data kind), ordered by contact id so a truncated snapshot is
 * deterministic. The cursor is read row by row (the provider windows it): nothing but one contact is held here.
 */
class AndroidContactsReader(private val context: Context) : ContactsReader {
    override fun canRead() = ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    override fun open(): ContactStream {
        val cursor = context.contentResolver.query(
            Phone.CONTENT_URI,
            arrayOf(Phone.CONTACT_ID, Phone.LOOKUP_KEY, Phone.DISPLAY_NAME_PRIMARY, Phone.NUMBER, Phone.TYPE, Phone.LABEL),
            null, null, "${Phone.CONTACT_ID} ASC",
        ) ?: return ContactAssembler(object : PhoneRows { override fun next(): RawPhoneRow? = null; override fun close() {} })
        return ContactAssembler(CursorRows(cursor))
    }

    private class CursorRows(private val c: Cursor) : PhoneRows {
        override fun next(): RawPhoneRow? {
            if (!c.moveToNext()) return null
            return RawPhoneRow(c.getLong(0), c.getString(1), c.getString(2), c.getString(3), c.getInt(4), c.getString(5))
        }
        override fun close() { c.close() }
    }
}
