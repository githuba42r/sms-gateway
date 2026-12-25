package com.a42r.smsgateway.mms

import android.Manifest
import androidx.core.net.toUri
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import androidx.core.content.ContextCompat
import java.io.InputStream

/**
 * `content://mms` + `/addr` + `/part`, read-only with READ_SMS (never written, never deleted, never downloaded). `date` is in SECONDS in
 * this provider: converted to milliseconds here. Columns that some OEM providers lack (`sub_id`) are read without. Nothing read is logged.
 */
class AndroidMmsSource(private val context: Context) : MmsSource {
    private val resolver get() = context.contentResolver

    override fun canRead() = ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED

    override fun heads(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<MmsHead> {
        val sel = "$BASE AND date >= ? AND (date > ? OR (date = ? AND _id > ?))"
        val args = arrayOf((sinceMs.coerceAtLeast(0) / 1000).toString(), (afterDateMs.coerceAtLeast(-1) / 1000).toString(), (afterDateMs.coerceAtLeast(-1) / 1000).toString(), afterId.toString())
        return readHeads(sel, args, "date ASC, _id ASC", limit)
    }

    /** M6. Device-only: whether the Samsung provider hands out a higher `_id` to a late download is the S25 check. Any failure = null (date window only). */
    override fun headsAfterId(afterId: Long, limit: Int): List<MmsHead>? =
        try { readHeads("$BASE AND _id > ?", arrayOf(afterId.toString()), "_id ASC", limit) } catch (e: RuntimeException) { null }

    private fun readHeads(sel: String, args: Array<String>, order: String, limit: Int): List<MmsHead> {
        val out = ArrayList<MmsHead>(limit)
        resolver.query(MMS, arrayOf("_id", "date", "msg_box", "m_type", "m_id"), sel, args, order)?.use { c ->
            val iId = c.getColumnIndexOrThrow("_id"); val iDate = c.getColumnIndexOrThrow("date"); val iBox = c.getColumnIndexOrThrow("msg_box")
            val iType = c.getColumnIndexOrThrow("m_type"); val iMid = c.getColumnIndexOrThrow("m_id")
            while (out.size < limit && c.moveToNext()) {
                if (!MmsMapper.isStorable(c.getInt(iBox), c.getInt(iType))) continue
                out += MmsHead(c.getLong(iId), c.getLong(iDate) * 1000, c.getInt(iBox), if (c.isNull(iMid)) null else c.getString(iMid))
            }
        }
        return out
    }

    override fun load(id: Long): MmsRow? {
        var head: MmsHead? = null; var subject: String? = null; var subId: Int? = null
        fun read(withSub: Boolean) {
            val cols = mutableListOf("_id", "date", "msg_box", "m_id", "sub", "sub_cs"); if (withSub) cols += "sub_id"
            resolver.query(MMS, cols.toTypedArray(), "_id = ?", arrayOf(id.toString()), null)?.use { c ->
                if (!c.moveToFirst()) return
                head = MmsHead(id, c.getLong(c.getColumnIndexOrThrow("date")) * 1000, c.getInt(c.getColumnIndexOrThrow("msg_box")),
                    c.getColumnIndexOrThrow("m_id").let { i -> if (c.isNull(i)) null else c.getString(i) })
                subject = MmsMapper.decodeSubject(c.getColumnIndexOrThrow("sub").let { i -> if (c.isNull(i)) null else c.getString(i) },
                    c.getColumnIndexOrThrow("sub_cs").let { i -> if (c.isNull(i)) null else c.getInt(i) })
                if (withSub) subId = c.getColumnIndex("sub_id").let { i -> if (i >= 0 && !c.isNull(i)) c.getInt(i) else null }
            }
        }
        try { read(true) } catch (e: IllegalArgumentException) { read(false) }
        val h = head ?: return null
        val addrs = ArrayList<MmsAddr>()
        resolver.query("content://mms/$id/addr".toUri(), arrayOf("address", "type"), null, null, null)?.use { c ->
            val iA = c.getColumnIndexOrThrow("address"); val iT = c.getColumnIndexOrThrow("type")
            while (c.moveToNext()) { val a = c.getString(iA) ?: continue; addrs += MmsAddr(a, c.getInt(iT)) }
        }
        val parts = ArrayList<MmsPartMeta>()
        resolver.query(PART, arrayOf("_id", "seq", "ct", "name", "fn", "cl"), "mid = ?", arrayOf(id.toString()), "seq ASC, _id ASC")?.use { c ->
            val iId = c.getColumnIndexOrThrow("_id"); val iSeq = c.getColumnIndexOrThrow("seq"); val iCt = c.getColumnIndexOrThrow("ct")
            val iName = c.getColumnIndexOrThrow("name"); val iFn = c.getColumnIndexOrThrow("fn"); val iCl = c.getColumnIndexOrThrow("cl")
            while (c.moveToNext()) {
                val ct = c.getString(iCt)
                val name = listOf(iName, iFn, iCl).firstNotNullOfOrNull { i -> c.getString(i)?.takeIf { it.isNotBlank() } }
                val partId = c.getLong(iId)
                parts += MmsPartMeta(partId, c.getInt(iSeq), ct, name, if (ct?.startsWith("text/plain") == true) readText(partId) else null)
            }
        }
        return MmsRow(h, subject, subId?.takeIf { it >= 0 }, addrs, parts)
    }

    /**
     * One text part on its own (L5): the part list no longer carries the `text` column, because one huge text would overflow the 2 MB
     * CursorWindow for the whole row set and abort the scan. If this single row is still too big, the part is read as a bounded stream.
     * Message content: never logged.
     */
    private fun readText(partId: Long): String? {
        try {
            resolver.query(PART, arrayOf("text"), "_id = ?", arrayOf(partId.toString()), null)?.use { c ->
                return if (c.moveToFirst() && !c.isNull(0)) c.getString(0) else null
            }
            return null
        } catch (e: RuntimeException) {   // SQLiteBlobTooBigException, or an IllegalStateException from the window
            return try {
                resolver.openInputStream("content://mms/part/$partId".toUri())?.use { MmsText.readBounded(it) }
            } catch (e2: Exception) { null }
        }
    }

    override fun waitingNotifications(sinceMs: Long): Int =
        resolver.query(MMS, arrayOf("_id"), "msg_box = 1 AND m_type = 130 AND date >= ?", arrayOf((sinceMs.coerceAtLeast(0) / 1000).toString()), null)?.use { it.count } ?: 0

    override fun openPart(partId: Long): InputStream? = try { resolver.openInputStream("content://mms/part/$partId".toUri()) } catch (e: Exception) { null }

    private companion object {
        const val BASE = "msg_box IN (1, 2) AND m_type IN (128, 132)"
        val MMS: Uri = "content://mms".toUri()
        val PART: Uri = "content://mms/part".toUri()
    }
}
