package com.a42r.smsgateway.mms

import android.util.Log
import com.a42r.smsgateway.db.MmsOutboxEntity
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.sms.InboundStatusStore
import com.a42r.smsgateway.sms.InboundUploader
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.ByteArrayInputStream
import java.io.InputStream
import java.security.MessageDigest

sealed interface MmsUploadOutcome {
    /** Nothing left, or stopped for a reason retrying now cannot fix (shown on the Messages page; the next trigger tries again). */
    object Done : MmsUploadOutcome
    /** Transient (5xx, network, generic 401): WorkManager backoff. Every MMS stays in the outbox. */
    object Retry : MmsUploadOutcome
    data class RetryAfter(val seconds: Long) : MmsUploadOutcome
    /** Metadata and live parts are uploaded; the attachments of older messages wait for an unmetered network (the Wi-Fi-only setting). */
    object WaitUnmetered : MmsUploadOutcome
}

/** Makes the small preview (at most [MAX_BYTES] of JPEG, 320 px) the phone builds for an inbound image; null = no preview. */
fun interface ThumbnailMaker { fun make(contentType: String, open: () -> InputStream?): ByteArray?
    companion object { const val MAX_BYTES = 64 * 1024; const val MAX_SIDE = 320 } }

/** The server's inbound MMS limits (spec 3.2): one part, one message, parts per message. */
object MmsInboundLimits { const val MAX_PART_BYTES = 8L * 1024 * 1024; const val MAX_MESSAGE_BYTES = 16L * 1024 * 1024; const val MAX_PARTS = 20 }

/**
 * Drains the MMS outbox: the metadata of up to [BATCH] MMS in one `POST /device/messages` (kind mms), then for each ordinal the server
 * says it still needs: the part bytes streamed from the telephony provider (SHA-256 first, then the signed PUT), or a preview made here.
 * Resumable: every run re-sends the metadata and the server answers with what is still missing. Attachments of OLDER messages (history)
 * wait for an unmetered network when the setting says so; live ones go on any network.
 *  - part 410: the message was deleted on the server, dropped.  413/422: the part can never be stored: marked missing, the rest goes on.
 *  - 507: over the account quota (the server keeps the text and marks the part missing).  404: the server lost the message, retried.
 *  - 422 on the metadata: that MMS is parked (content deleted, counted).  429: RetryAfter.  5xx/network: Retry.  401: like SMS.
 * Logs carry counts and codes only.
 */
class MmsUploader(
    private val api: MmsApi,
    private val store: MmsStore,
    private val source: MmsSource,
    private val thumbs: ThumbnailMaker,
    private val settings: MmsSettings,
    private val status: InboundStatusStore,
    private val pairedDeviceId: () -> String?,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val batch: Int = BATCH,
) {
    private val mutex = Mutex()

    /** [unmetered]: the active network is not metered (or the run was started under the unmetered constraint). */
    suspend fun run(unmetered: Boolean): MmsUploadOutcome = mutex.withLock { withContext(io) { drain(unmetered) } }

    private class Prepared(val row: MmsOutboxEntity, val item: MmsUploadItem, val contentParts: Map<Int, StoredPart>, val thumbs: Map<Int, ByteArray>)

    private sealed interface RowResult {
        object Done : RowResult
        object Deferred : RowResult
        data class Stop(val outcome: MmsUploadOutcome, val code: String?) : RowResult
    }

    private suspend fun drain(unmetered: Boolean): MmsUploadOutcome {
        val deviceId = runCatching { pairedDeviceId() }.getOrNull() ?: return MmsUploadOutcome.Done
        val skipped = HashSet<String>()
        var uploaded = 0
        var limit = batch
        repeat(MAX_ROUNDS) {
            val todo = store.pending(deviceId, LOOKAHEAD).filter { it.key !in skipped }.take(limit)
            if (todo.isEmpty()) {
                if (uploaded > 0) Log.i(TAG, "mms uploaded count=$uploaded")
                status.recordUpload(true, null)
                return if (skipped.isNotEmpty()) MmsUploadOutcome.WaitUnmetered else MmsUploadOutcome.Done
            }
            val prepared = todo.map(::prepare)
            val out = try { api.uploadMms(prepared.map { it.item }) }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { return MmsUploadOutcome.Done }
            catch (e: PairingInvalidException) { return fail("unauthorized", MmsUploadOutcome.Retry) }
            catch (e: NotPairedException) { return MmsUploadOutcome.Done }
            catch (e: InsecureServerException) { return fail("insecure_server", MmsUploadOutcome.Done) }
            catch (e: GatewayIoException) { MmsMetaOutcome.RetryLater(null) }
            when (out) {
                is MmsMetaOutcome.Ok -> {
                    // `parts_needed` lists every stored item, also an item the server matched to our own sent job (nothing wanted): both count as acknowledged.
                    val acked = out.acked.toSet() + out.partsNeeded.keys
                    val mine = prepared.filter { it.row.key in acked }
                    if (mine.isEmpty()) return fail("not_acknowledged", MmsUploadOutcome.Retry)
                    for (p in mine) {
                        when (val r = sendParts(p, out.partsNeeded[p.row.key].orEmpty(), unmetered)) {
                            RowResult.Done -> { store.complete(p.row.key); uploaded++ }
                            RowResult.Deferred -> skipped += p.row.key
                            is RowResult.Stop -> return if (r.code == null) r.outcome else fail(r.code, r.outcome)
                        }
                    }
                    prepared.filter { it.row.key !in acked }.forEach { skipped += it.row.key }       // not acknowledged: the next run offers it again
                }
                MmsMetaOutcome.Duplicate -> { prepared.forEach { store.complete(it.row.key) }; uploaded += prepared.size }
                is MmsMetaOutcome.Invalid -> {
                    val code = out.code?.take(32) ?: "invalid"
                    val idx = out.index
                    if (idx != null && idx in prepared.indices) store.park(prepared[idx].row.key, code) else prepared.forEach { store.park(it.row.key, code) }
                    Log.i(TAG, "mms refused by server code=$code")
                }
                MmsMetaOutcome.TooLarge -> if (prepared.size > 1) limit = prepared.size / 2 else store.park(prepared[0].row.key, "too_large")
                is MmsMetaOutcome.RateLimited -> {
                    val s = (out.retryAfterS ?: InboundUploader.DEFAULT_RETRY_AFTER_S).coerceIn(InboundUploader.MIN_RETRY_AFTER_S, InboundUploader.MAX_RETRY_AFTER_S)
                    status.deferUploads(now() + s * 1000)
                    return fail("rate_limited", MmsUploadOutcome.RetryAfter(s))
                }
                is MmsMetaOutcome.Rejected -> return fail("http_${out.http}", MmsUploadOutcome.Done)
                is MmsMetaOutcome.RetryLater -> return fail(out.http?.let { "server_$it" } ?: "network", MmsUploadOutcome.Retry)
            }
        }
        return MmsUploadOutcome.Retry
    }

    /** Sizes the readable parts, makes the previews, and builds the metadata item. Parts that are gone or too large are left out. */
    private fun prepare(row: MmsOutboxEntity): Prepared {
        val parts = store.parts(row)
        val decls = ArrayList<MmsPartDecl>(); val content = LinkedHashMap<Int, StoredPart>(); val thumbBytes = LinkedHashMap<Int, ByteArray>()
        var total = 0L
        parts.forEachIndexed { ordinal, p ->
            if (decls.size + 2 > MmsInboundLimits.MAX_PARTS) return@forEachIndexed
            val size = sizeOf(p.id) ?: return@forEachIndexed
            if (size <= 0 || size > MmsInboundLimits.MAX_PART_BYTES || total + size > MmsInboundLimits.MAX_MESSAGE_BYTES) return@forEachIndexed
            total += size
            decls += MmsPartDecl(ordinal, p.contentType, size, p.name, "content", null); content[ordinal] = p
            if (p.contentType.startsWith("image/")) {
                // A huge image can exhaust the heap while decoding: no thumbnail then, the part itself still goes.
                val t = try { thumbs.make(p.contentType) { source.openPart(p.id) } } catch (e: Exception) { null } catch (e: OutOfMemoryError) { null }
                if (t != null && t.isNotEmpty() && t.size <= ThumbnailMaker.MAX_BYTES) {
                    val to = parts.size + ordinal
                    decls += MmsPartDecl(to, "image/jpeg", t.size.toLong(), null, "thumb", ordinal); thumbBytes[to] = t
                }
            }
        }
        val item = MmsUploadItem(row.key, row.direction, row.address, row.body, row.subId, row.tsMs, row.subject?.let { MmsMapper.truncate(it, MmsMapper.MAX_SUBJECT_CHARS) }, store.participants(row), row.mmsMessageId, decls)
        return Prepared(row, item, content, thumbBytes)
    }

    /** Bytes of a provider part, counted by reading it once (null = it cannot be opened: deleted on the phone). */
    private fun sizeOf(partId: Long): Long? = try {
        source.openPart(partId)?.use { ins -> val buf = ByteArray(32 * 1024); var n = 0L; while (true) { val r = ins.read(buf); if (r < 0) break; n += r; if (n > MmsInboundLimits.MAX_PART_BYTES) break }; n }
    } catch (e: java.io.IOException) { null } catch (e: SecurityException) { null }

    private suspend fun sendParts(p: Prepared, needed: List<Int>, unmetered: Boolean): RowResult {
        val key = p.row.key
        val allowed = p.row.live || unmetered || !settings.historyWifiOnly
        if (needed.isNotEmpty() && !allowed) return RowResult.Deferred
        for (ordinal in needed) {
            val body: PartBody? = when {
                ordinal in p.contentParts -> providerPart(p.contentParts.getValue(ordinal).id)
                ordinal in p.thumbs -> BytesPartBody(p.thumbs.getValue(ordinal))
                else -> null
            }
            val out = try { if (body != null) api.putPart(key, ordinal, body) else api.putPartMissing(key, ordinal) }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { return RowResult.Stop(MmsUploadOutcome.Done, null) }
            catch (e: PairingInvalidException) { return RowResult.Stop(MmsUploadOutcome.Retry, "unauthorized") }
            catch (e: NotPairedException) { return RowResult.Stop(MmsUploadOutcome.Done, null) }
            catch (e: InsecureServerException) { return RowResult.Stop(MmsUploadOutcome.Done, "insecure_server") }
            catch (e: GatewayIoException) { PartOutcome.RetryLater(null) }
            catch (e: java.io.IOException) { PartOutcome.RetryLater(null) }
            when (out) {
                PartOutcome.Stored, PartOutcome.QuotaExceeded -> {}
                PartOutcome.Deleted -> return RowResult.Done                    // deleted on the server: nothing more for this MMS
                is PartOutcome.Refused -> try { api.putPartMissing(key, ordinal) } catch (e: CancellationException) { throw e } catch (e: Exception) { }
                PartOutcome.Unknown -> return RowResult.Stop(MmsUploadOutcome.Retry, "unknown_message")
                is PartOutcome.RateLimited -> {
                    val s = (out.retryAfterS ?: InboundUploader.DEFAULT_RETRY_AFTER_S).coerceIn(InboundUploader.MIN_RETRY_AFTER_S, InboundUploader.MAX_RETRY_AFTER_S)
                    status.deferUploads(now() + s * 1000)
                    return RowResult.Stop(MmsUploadOutcome.RetryAfter(s), "rate_limited")
                }
                is PartOutcome.Rejected -> return RowResult.Stop(MmsUploadOutcome.Done, "http_${out.http}")
                is PartOutcome.RetryLater -> return RowResult.Stop(MmsUploadOutcome.Retry, out.http?.let { "server_$it" } ?: "network")
            }
        }
        return RowResult.Done
    }

    /** A provider part as a two-pass body (hash first, then send); null if it vanished or grew past the cap. */
    private fun providerPart(partId: Long): PartBody? {
        val md = MessageDigest.getInstance("SHA-256"); var n = 0L
        try {
            val ins = source.openPart(partId) ?: return null
            ins.use { val buf = ByteArray(32 * 1024); while (true) { val r = it.read(buf); if (r < 0) break; md.update(buf, 0, r); n += r; if (n > MmsInboundLimits.MAX_PART_BYTES) return null } }
        } catch (e: java.io.IOException) { return null } catch (e: SecurityException) { return null }
        val hex = md.digest().joinToString("") { "%02x".format(it) }
        val size = n
        return object : PartBody {
            override val size = size
            override val sha256Hex = hex
            override fun open(): InputStream = source.openPart(partId) ?: throw java.io.IOException("part_gone")
        }
    }

    private class BytesPartBody(private val b: ByteArray) : PartBody {
        override val size = b.size.toLong()
        override val sha256Hex = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
        override fun open(): InputStream = ByteArrayInputStream(b)
    }

    private fun fail(code: String, outcome: MmsUploadOutcome): MmsUploadOutcome {
        status.recordUpload(false, code)
        Log.i(TAG, "mms upload stopped code=$code")
        return outcome
    }

    companion object {
        const val BATCH = 10
        private const val LOOKAHEAD = 200
        private const val MAX_ROUNDS = 100
        private const val TAG = "GwMmsUp"
    }
}
