package com.a42r.smsgateway.sms

import android.util.Log
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.UploadItem
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** What to upload from the phone's SMS store. */
sealed interface HistoryRequest {
    val wire: String
    /** The last [days] days; 0 = everything. The settings page's "Upload existing messages". */
    data class DaysBack(val days: Int) : HistoryRequest { override val wire get() = "days:$days" }
    /**
     * The `sync` doorbell (web Resync). The first one of a pairing (until a run over everything has finished) and one for a server
     * that has nothing from this phone upload everything; afterwards everything newer than the server's cursor, with one day of
     * overlap (Task 57: before, a single live text made the cursor "now", so older texts never reached the server this way).
     */
    object ServerCursor : HistoryRequest { override val wire get() = "cursor"; override fun toString() = "ServerCursor" }

    companion object {
        val DAYS_CHOICES = listOf(7, 30, 90, 0)
        const val DEFAULT_DAYS = 30
        fun fromWire(s: String?): HistoryRequest? = when {
            s == "cursor" -> ServerCursor
            s != null && s.startsWith("days:") -> s.removePrefix("days:").toIntOrNull()?.takeIf { it in DAYS_CHOICES }?.let { DaysBack(it) }
            else -> null
        }
    }
}

/** One row of `content://sms` (inbox type 1 or sent type 2). Message content: never log it. */
data class HistoryRow(val id: Long, val type: Int, val address: String?, val body: String?, val dateMs: Long, val dateSentMs: Long, val subId: Int?)

/** The phone's SMS store, read in keyset pages ordered by (date, _id): rows with date >= [sinceMs] after (afterDateMs, afterId). */
interface SmsSource {
    /** READ_SMS granted. */
    fun canRead(): Boolean
    fun page(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<HistoryRow>
}

sealed interface HistoryOutcome {
    object Done : HistoryOutcome
    object Retry : HistoryOutcome
    data class RetryAfter(val seconds: Long) : HistoryOutcome
    /** Stopped (WorkManager stop, or the user cancelled): progress is kept unless it was a cancel. */
    object Stopped : HistoryOutcome
}

/**
 * Uploads existing SMS (inbox and sent; MMS is never read) in the same batch format as live messages, oldest first, straight from
 * the provider: nothing is copied into the outbox. Keys are the same as for live reception (inbox: the SMS timestamp `date_sent`,
 * sent: `date`), so a message already uploaded live is skipped (ledger) or, if not in the ledger any more, is a harmless server
 * duplicate. Progress (keyset position, counts) is persisted after every page so a retry, a reboot or the 10-minute WorkManager
 * limit resumes instead of restarting; a cancel moves the generation on so a still-running page can never write again.
 */
class HistorySync(
    private val api: GatewayApi,
    private val source: SmsSource,
    private val outbox: InboundOutbox,
    private val status: InboundStatusStore,
    private val pairedDeviceId: () -> String?,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val pageSize: Int = MessageLimits.MAX_BATCH,
) {
    private val mutex = Mutex()

    fun cancel() = status.cancelHistory()

    /** The worker gave up retrying: end the run with a visible error instead of leaving it "in progress". */
    fun abandon(error: String) = end(null, error)

    suspend fun run(request: HistoryRequest, isStopped: () -> Boolean = { false }): HistoryOutcome = mutex.withLock {
        withContext(io) {
            try { runLocked(request, isStopped) }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { HistoryOutcome.Done }
            catch (e: NotPairedException) { HistoryOutcome.Done }
            catch (e: PairingInvalidException) { end(null, "unauthorized"); HistoryOutcome.Done }
            catch (e: InsecureServerException) { end(null, "insecure_server"); HistoryOutcome.Done }
            catch (e: SecurityException) { end(null, "no_permission"); HistoryOutcome.Done }
        }
    }

    /** Ends the run; [keep] = save the progress so the next run resumes (false once the run was already finished with an error). */
    private class Stop(val outcome: HistoryOutcome, val keep: Boolean = true) : Exception(null, null, false, false)

    private suspend fun runLocked(request: HistoryRequest, isStopped: () -> Boolean): HistoryOutcome {
        if (runCatching { pairedDeviceId() }.getOrNull() == null) return HistoryOutcome.Done
        if (!source.canRead()) { end(null, "no_permission"); return HistoryOutcome.Done }
        var p = status.historyProgress()?.takeIf { it.request == request.wire } ?: start(request) ?: return lastOutcome
        while (true) {
            if (isStopped() || p.gen != status.generation) { status.saveProgress(p); return HistoryOutcome.Stopped }
            val rows = source.page(p.sinceMs, p.afterDateMs, p.afterId, pageSize)
            if (rows.isEmpty()) {
                if (status.finishHistory(p, null)) Log.i(TAG, "history uploaded count=${p.uploaded} skipped=${p.skipped}")
                return HistoryOutcome.Done
            }
            val (items, unusable) = toItems(rows)
            val acked = outbox.ackedAmong(items.map { it.deviceMsgId })
            val todo = items.filter { it.deviceMsgId !in acked }
            val r = try { send(todo) } catch (e: Stop) { if (e.keep) status.saveProgress(p); return e.outcome }
            val last = rows.last()
            p = p.copy(afterDateMs = last.dateMs, afterId = last.id, uploaded = p.uploaded + r.first, skipped = p.skipped + unusable + acked.size + r.second)
            status.saveProgress(p)
        }
    }

    private var lastOutcome: HistoryOutcome = HistoryOutcome.Done

    /** A fresh run; null (with [lastOutcome] set) if the server cursor could not be read. */
    private suspend fun start(request: HistoryRequest): HistoryProgress? {
        val t = now()
        val since = when (request) {
            is HistoryRequest.DaysBack -> if (request.days == 0) 0L else t - request.days * DAY_MS
            HistoryRequest.ServerCursor -> when (val c = try { api.syncCursor() } catch (e: GatewayIoException) { CursorOutcome.RetryLater(null) }) {
                is CursorOutcome.Ok -> c.maxTsMs?.takeIf { status.fullHistoryDone }?.let { (it - OVERLAP_MS).coerceAtLeast(0) } ?: 0L
                is CursorOutcome.RateLimited -> { lastOutcome = HistoryOutcome.RetryAfter(retryAfter(c.retryAfterS)); return null }
                is CursorOutcome.RetryLater -> { lastOutcome = HistoryOutcome.Retry; return null }
                is CursorOutcome.Rejected -> { end(null, "http_${c.http}"); lastOutcome = HistoryOutcome.Done; return null }
            }
        }
        return status.beginHistory(request, since)
    }

    /** Usable rows as upload items, and how many rows could never be stored (no sender, body over the limit, other types). */
    private fun toItems(rows: List<HistoryRow>): Pair<List<UploadItem>, Int> {
        var unusable = 0
        val items = rows.mapNotNull { r ->
            val dir = when (r.type) { TYPE_INBOX -> "in"; TYPE_SENT -> "out"; else -> null }
            val addr = r.address?.trim()?.takeIf { it.isNotEmpty() }
            val body = r.body ?: ""
            if (dir == null || addr == null || MessageLimits.problem(dir, addr, body) != null) { unusable++; return@mapNotNull null }
            val ts = if (dir == "in" && r.dateSentMs > 0) r.dateSentMs else r.dateMs
            val sub = r.subId?.takeIf { it >= 0 }
            UploadItem(InboundKey.of(dir, addr, ts, body, sub), dir, addr, body, sub, ts)
        }
        return items to unusable
    }

    /** Uploads one page: (stored or already stored, refused). Throws [Stop] for 429 / 5xx / other 4xx. */
    private suspend fun send(items: List<UploadItem>): Pair<Int, Int> {
        if (items.isEmpty()) return 0 to 0
        var list = items
        var refused = 0
        while (list.isNotEmpty()) {
            val out = try { api.uploadMessages(list) } catch (e: GatewayIoException) { MessagesOutcome.RetryLater(null) }
            when (out) {
                is MessagesOutcome.Ok, MessagesOutcome.Duplicate -> return list.size to refused
                is MessagesOutcome.Invalid -> {
                    val idx = out.index
                    if (idx == null || idx !in list.indices) return 0 to refused + list.size
                    list = list.filterIndexed { i, _ -> i != idx }; refused++
                }
                MessagesOutcome.TooLarge -> {
                    if (list.size == 1) return 0 to refused + 1
                    val half = list.size / 2
                    val a = send(list.subList(0, half)); val b = send(list.subList(half, list.size))
                    return a.first + b.first to refused + a.second + b.second
                }
                is MessagesOutcome.RateLimited -> throw Stop(HistoryOutcome.RetryAfter(retryAfter(out.retryAfterS)))
                is MessagesOutcome.RetryLater -> throw Stop(HistoryOutcome.Retry)
                is MessagesOutcome.Rejected -> {
                    end(null, "http_${out.http}")
                    throw Stop(HistoryOutcome.Done, keep = false)
                }
            }
        }
        return 0 to refused
    }

    private fun end(p: HistoryProgress?, error: String) {
        if (p != null) status.finishHistory(p, error) else status.historyProgress()?.let { status.finishHistory(it, error) } ?: status.recordHistoryError(error)
        Log.i(TAG, "history upload stopped code=$error")
    }

    private fun retryAfter(s: Long?) = (s ?: InboundUploader.DEFAULT_RETRY_AFTER_S).coerceIn(InboundUploader.MIN_RETRY_AFTER_S, InboundUploader.MAX_RETRY_AFTER_S)

    companion object {
        const val DAY_MS = 86_400_000L
        /** Re-read one day before the server's newest message: a message that arrived late (older SMS timestamp) is not missed. */
        const val OVERLAP_MS = DAY_MS
        const val TYPE_INBOX = 1
        const val TYPE_SENT = 2
        private const val TAG = "GwHistory"
    }
}
