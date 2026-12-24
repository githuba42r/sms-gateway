package com.a42r.smsgateway.sms

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.Telephony
import androidx.core.content.ContextCompat

/**
 * `content://sms` (SMS only: the MMS tables are never queried), inbox and sent box, keyset-paged by (date, _id). Reads at most
 * [limit] rows from the cursor and closes it. `sub_id` is not in every OEM's provider: then it is read without it (null).
 */
class AndroidSmsSource(private val context: Context) : SmsSource {
    override fun canRead() = ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED

    override fun page(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<HistoryRow> = try {
        query(sinceMs, afterDateMs, afterId, limit, withSub = true)
    } catch (e: IllegalArgumentException) {
        query(sinceMs, afterDateMs, afterId, limit, withSub = false)
    }

    private fun query(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int, withSub: Boolean): List<HistoryRow> {
        val cols = mutableListOf(Telephony.Sms._ID, Telephony.Sms.TYPE, Telephony.Sms.ADDRESS, Telephony.Sms.BODY, Telephony.Sms.DATE, Telephony.Sms.DATE_SENT)
        if (withSub) cols += Telephony.Sms.SUBSCRIPTION_ID
        val sel = "${Telephony.Sms.TYPE} IN (${Telephony.Sms.MESSAGE_TYPE_INBOX}, ${Telephony.Sms.MESSAGE_TYPE_SENT}) AND ${Telephony.Sms.DATE} >= ? AND " +
            "(${Telephony.Sms.DATE} > ? OR (${Telephony.Sms.DATE} = ? AND ${Telephony.Sms._ID} > ?))"
        val args = arrayOf(sinceMs.toString(), afterDateMs.toString(), afterDateMs.toString(), afterId.toString())
        val out = ArrayList<HistoryRow>(limit)
        context.contentResolver.query(Telephony.Sms.CONTENT_URI, cols.toTypedArray(), sel, args,
            "${Telephony.Sms.DATE} ASC, ${Telephony.Sms._ID} ASC")?.use { c ->
            val iId = c.getColumnIndexOrThrow(Telephony.Sms._ID); val iType = c.getColumnIndexOrThrow(Telephony.Sms.TYPE)
            val iAddr = c.getColumnIndexOrThrow(Telephony.Sms.ADDRESS); val iBody = c.getColumnIndexOrThrow(Telephony.Sms.BODY)
            val iDate = c.getColumnIndexOrThrow(Telephony.Sms.DATE); val iSent = c.getColumnIndexOrThrow(Telephony.Sms.DATE_SENT)
            val iSub = if (withSub) c.getColumnIndex(Telephony.Sms.SUBSCRIPTION_ID) else -1
            while (out.size < limit && c.moveToNext()) {
                out += HistoryRow(c.getLong(iId), c.getInt(iType), c.getString(iAddr), c.getString(iBody), c.getLong(iDate),
                    if (c.isNull(iSent)) 0 else c.getLong(iSent), if (iSub >= 0 && !c.isNull(iSub)) c.getInt(iSub) else null)
            }
        }
        return out
    }
}
