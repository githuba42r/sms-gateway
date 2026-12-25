package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.db.MmsDao
import com.a42r.smsgateway.db.MmsOutboxEntity
import com.a42r.smsgateway.net.SignedJob
import com.a42r.smsgateway.sms.Clock
import com.a42r.smsgateway.sms.FakeOutboxDao
import com.a42r.smsgateway.sms.InboundStatusStore
import java.io.ByteArrayInputStream
import java.io.File
import java.io.InputStream

/** In-memory twin of [MmsDao] with the same SQL semantics (INSERT OR IGNORE, ORDER BY tsMs, enqueuedMs, key). */
class FakeMmsDao : MmsDao {
    val rows = LinkedHashMap<String, MmsOutboxEntity>()
    private fun order(r: Collection<MmsOutboxEntity>) = r.sortedWith(compareBy({ it.tsMs }, { it.enqueuedMs }, { it.key }))
    override fun insertMms(row: MmsOutboxEntity): Long { if (row.key in rows) return -1; rows[row.key] = row; return rows.size.toLong() }
    override fun oldestMms(deviceId: String, limit: Int) = order(rows.values.filter { it.deviceId == deviceId }).take(limit)
    override fun oldestMmsKeys(n: Int) = order(rows.values).take(n).map { it.key }
    override fun deleteMms(keys: List<String>) { keys.forEach { rows.remove(it) } }
    override fun deleteMmsOtherDevices(deviceId: String): Int { val k = rows.values.filter { it.deviceId != deviceId }.map { it.key }; k.forEach { rows.remove(it) }; return k.size }
    override fun mmsCount() = rows.size
    override fun mmsHistoryCount() = rows.values.count { !it.live }
    override fun clearMms() { rows.clear() }
}

class MmsEnv(val dao: FakeMmsDao = FakeMmsDao(), val ledgerDao: FakeOutboxDao = FakeOutboxDao(), val kv: MemoryKv = MemoryKv(), val clock: Clock = Clock(), cap: Int = MmsStore.CAP) {
    val status = InboundStatusStore(kv)
    val store = MmsStore(dao, ledgerDao, { it() }, status, clock::now, cap)
}

/** A scripted provider. [partData] maps a part id to its bytes (missing id = the part was deleted on the phone). */
class FakeMmsSource(var rows: List<MmsRow> = emptyList(), val partData: MutableMap<Long, ByteArray> = HashMap()) : MmsSource {
    var readable = true
    var waiting = 0
    var headCalls = 0
    val loaded = mutableListOf<Long>()
    val opened = mutableListOf<Long>()
    var failOpen: Throwable? = null
    /** false = a provider that cannot answer the `_id` query (the real one returns null on any failure). */
    var idQuery = true
    var idCalls = 0
    override fun canRead() = readable
    override fun headsAfterId(afterId: Long, limit: Int): List<MmsHead>? {
        idCalls++
        if (!idQuery) return null
        return rows.map { it.head }.filter { it.id > afterId }.sortedBy { it.id }.take(limit)
    }
    override fun heads(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<MmsHead> {
        headCalls++
        return rows.map { it.head }.filter { it.dateMs >= sinceMs && (it.dateMs > afterDateMs || (it.dateMs == afterDateMs && it.id > afterId)) }
            .sortedWith(compareBy({ it.dateMs }, { it.id })).take(limit)
    }
    override fun load(id: Long): MmsRow? { loaded += id; return rows.firstOrNull { it.head.id == id } }
    override fun waitingNotifications(sinceMs: Long) = waiting
    override fun openPart(partId: Long): InputStream? { opened += partId; failOpen?.let { throw it }; return partData[partId]?.let { ByteArrayInputStream(it) } }
}

fun mmsRow(id: Long, dateS: Long, mId: String? = "<m$id@x>", box: Int = 1, from: String? = "+61400000001", to: List<String> = listOf("+61499999999"),
           text: String? = "hi", media: List<Triple<Long, String, String?>> = emptyList(), subject: String? = null, subId: Int? = 1) = MmsRow(
    MmsHead(id, dateS * 1000, box, mId), subject, subId,
    listOfNotNull(from?.let { MmsAddr(it, MmsMapper.ADDR_FROM) }) + to.map { MmsAddr(it, MmsMapper.ADDR_TO) },
    listOf(MmsPartMeta(id * 100, 0, "application/smil", "smil.xml", null)) +
        listOfNotNull(text?.let { MmsPartMeta(id * 100 + 1, 1, "text/plain", "text_0.txt", it) }) +
        media.mapIndexed { i, m -> MmsPartMeta(m.first, 2 + i, m.second, m.third, null) },
)

fun mmsJob(id: String = "job-1", to: String = "+61412345678", text: String = "hello", sim: Int? = 2, lease: Long = 1_800_000_600L,
           attachments: List<MmsAttachmentRef> = emptyList(), subject: String? = null) =
    SignedJob(id, to, text, sim, lease, "ch", kind = "mms", subject = subject, attachments = attachments)

fun sha256(b: ByteArray) = MmsPduEncoder.sha256Hex(b)

class FakeMmsGateway : MmsManagerGateway {
    var permission = true
    var validSubs: Set<Int>? = null
    var carrierMax: Int? = 1_000_000
    var country: String? = null
    val sends = mutableListOf<Triple<String, Int?, ByteArray>>()
    var throwOnSend: Throwable? = null
    var onSend: (String, File) -> Unit = { _, _ -> }
    val revoked = mutableListOf<String>()
    override fun revoke(pdu: File) { revoked += pdu.name }
    override fun hasSendPermission() = permission
    override fun isValidSubscription(subscriptionId: Int) = validSubs?.contains(subscriptionId) ?: true
    override fun simCountryIso(subscriptionId: Int?) = country
    override fun carrierMaxBytes(subscriptionId: Int?) = carrierMax
    override fun send(jobId: String, subscriptionId: Int?, pdu: File) {
        onSend(jobId, pdu); sends += Triple(jobId, subscriptionId, pdu.readBytes())
        throwOnSend?.let { throw it }
    }
}

/** A fake server for the MMS calls. [attachments] maps an attachment id to the bytes the server hands out. */
class FakeMmsApi : MmsApi {
    val uploads = mutableListOf<List<MmsUploadItem>>()
    val metaOutcomes = ArrayDeque<Any>()                  // MmsMetaOutcome | Throwable | (List<MmsUploadItem>) -> MmsMetaOutcome
    /** Default answer: acknowledge everything and ask for every declared ordinal. */
    var default: (List<MmsUploadItem>) -> MmsMetaOutcome = { items -> MmsMetaOutcome.Ok(items.map { it.deviceMsgId }, items.associate { it.deviceMsgId to it.parts.map { p -> p.ordinal } }) }
    class Put(val id: String, val ordinal: Int, val size: Long, val sha: String, val bytes: ByteArray)
    val puts = mutableListOf<Put>()
    val missing = mutableListOf<Pair<String, Int>>()
    val putOutcomes = ArrayDeque<Any>()                   // PartOutcome | Throwable
    val attachments = HashMap<String, ByteArray>()
    val downloads = mutableListOf<Pair<String, String>>()
    var downloadOutcome: ((String) -> DownloadOutcome?)? = null
    /** Runs inside every download before it answers (e.g. suspends forever, so the test can cancel mid-download). */
    var downloadGate: (suspend () -> Unit)? = null

    @Suppress("UNCHECKED_CAST")
    override suspend fun uploadMms(items: List<MmsUploadItem>): MmsMetaOutcome {
        uploads += items
        return when (val n = if (metaOutcomes.isEmpty()) null else metaOutcomes.removeFirst()) {
            null -> default(items); is Throwable -> throw n; is MmsMetaOutcome -> n
            else -> (n as (List<MmsUploadItem>) -> MmsMetaOutcome)(items)
        }
    }
    override suspend fun putPart(deviceMsgId: String, ordinal: Int, body: PartBody): PartOutcome {
        val bytes = body.open().use { it.readBytes() }
        puts += Put(deviceMsgId, ordinal, body.size, body.sha256Hex, bytes)
        return when (val n = if (putOutcomes.isEmpty()) null else putOutcomes.removeFirst()) { null -> PartOutcome.Stored; is Throwable -> throw n; else -> n as PartOutcome }
    }
    override suspend fun putPartMissing(deviceMsgId: String, ordinal: Int): PartOutcome { missing += deviceMsgId to ordinal; return PartOutcome.Stored }
    override suspend fun downloadAttachment(jobId: String, attachmentId: String, dest: File, maxBytes: Long): DownloadOutcome {
        downloads += jobId to attachmentId
        downloadGate?.invoke()
        downloadOutcome?.invoke(attachmentId)?.let { return it }
        val b = attachments[attachmentId] ?: return DownloadOutcome.Gone(404)
        dest.writeBytes(b)
        return DownloadOutcome.Ok(b.size.toLong(), sha256(b))
    }
}
