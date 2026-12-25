package com.a42r.smsgateway.mms

import android.Manifest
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
        val sel = "msg_box IN (1, 2) AND m_type IN (128, 132) AND date >= ? AND (date > ? OR (date = ? AND _id > ?))"
        val args = arrayOf((sinceMs.coerceAtLeast(0) / 1000).toString(), (afterDateMs.coerceAtLeast(-1) / 1000).toString(), (afterDateMs.coerceAtLeast(-1) / 1000).toString(), afterId.toString())
        val out = ArrayList<MmsHead>(limit)
        resolver.query(MMS, arrayOf("_id", "date", "msg_box", "m_type", "m_id"), sel, args, "date ASC, _id ASC")?.use { c ->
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
        resolver.query(Uri.parse("content://mms/$id/addr"), arrayOf("address", "type"), null, null, null)?.use { c ->
            val iA = c.getColumnIndexOrThrow("address"); val iT = c.getColumnIndexOrThrow("type")
            while (c.moveToNext()) { val a = c.getString(iA) ?: continue; addrs += MmsAddr(a, c.getInt(iT)) }
        }
        val parts = ArrayList<MmsPartMeta>()
        resolver.query(PART, arrayOf("_id", "seq", "ct", "name", "fn", "cl", "text"), "mid = ?", arrayOf(id.toString()), "seq ASC, _id ASC")?.use { c ->
            val iId = c.getColumnIndexOrThrow("_id"); val iSeq = c.getColumnIndexOrThrow("seq"); val iCt = c.getColumnIndexOrThrow("ct")
            val iName = c.getColumnIndexOrThrow("name"); val iFn = c.getColumnIndexOrThrow("fn"); val iCl = c.getColumnIndexOrThrow("cl"); val iText = c.getColumnIndexOrThrow("text")
            while (c.moveToNext()) {
                val ct = c.getString(iCt)
                val name = listOf(iName, iFn, iCl).firstNotNullOfOrNull { i -> c.getString(i)?.takeIf { it.isNotBlank() } }
                parts += MmsPartMeta(c.getLong(iId), c.getInt(iSeq), ct, name, if (ct?.startsWith("text/plain") == true) c.getString(iText) else null)
            }
        }
        return MmsRow(h, subject, subId?.takeIf { it >= 0 }, addrs, parts)
    }

    override fun waitingNotifications(sinceMs: Long): Int =
        resolver.query(MMS, arrayOf("_id"), "msg_box = 1 AND m_type = 130 AND date >= ?", arrayOf((sinceMs.coerceAtLeast(0) / 1000).toString()), null)?.use { it.count } ?: 0

    override fun openPart(partId: Long): InputStream? = try { resolver.openInputStream(Uri.parse("content://mms/part/$partId")) } catch (e: Exception) { null }

    private companion object {
        val MMS: Uri = Uri.parse("content://mms")
        val PART: Uri = Uri.parse("content://mms/part")
    }
}
