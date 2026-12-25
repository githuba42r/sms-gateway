package com.a42r.smsgateway.mms

import android.util.Log
import com.a42r.smsgateway.data.KeyValueStore
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.sms.HistoryOutcome
import com.a42r.smsgateway.sms.HistoryRequest
import com.a42r.smsgateway.sms.HistorySync
import com.a42r.smsgateway.sms.InboundUploader
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Where the live scan stopped and how far a history run got. Plain `gw_state` keys with the `in_` prefix: every wipe forgets them. */
class MmsCursorStore(private val kv: KeyValueStore) {
    private val json = Json { ignoreUnknownKeys = true }
    fun liveDateMs(): Long? = kv.get(LIVE)?.toLongOrNull()
    fun saveLive(dateMs: Long) { kv.put(LIVE, dateMs.toString()) }
    /** The highest provider `_id` the live scan has handled: a second watermark that does not depend on `date` (M6). Null until seeded. */
    fun liveId(): Long? = kv.get(LIVE_ID)?.toLongOrNull()
    fun saveLiveId(id: Long) { kv.put(LIVE_ID, id.toString()) }

    @Serializable data class Progress(val request: String, val sinceMs: Long, val afterDateMs: Long = -1, val afterId: Long = -1, val queued: Int = 0)
    fun progress(): Progress? = kv.get(HIST)?.let { runCatching { json.decodeFromString(Progress.serializer(), it) }.getOrNull() }
    fun saveProgress(p: Progress) { kv.put(HIST, json.encodeToString(Progress.serializer(), p)) }
    fun finishHistory() { kv.remove(HIST) }

    private companion object { const val LIVE = "in_mms_live_ms"; const val LIVE_ID = "in_mms_live_id"; const val HIST = "in_mms_hist" }
}

/** What one live scan found. [waiting]: MMS notifications the default app has not downloaded (yet): scan again later. */
data class ScanResult(val added: Int, val waiting: Int)

/**
 * Finds MMS in the telephony provider and writes them to the [MmsStore]. Two modes:
 *  - live: everything since the live cursor (minus a look-back, because the default app may finish a download long after the push);
 *    already known keys are skipped by the ledger before any part is read.
 *  - history: everything since a start time in keyset pages (progress persisted, resumable), paced so the outbox never overflows.
 * Never reads message content into a log. Serialised by a mutex.
 */
class MmsScanner(
    private val source: MmsSource,
    private val store: MmsStore,
    private val cursors: MmsCursorStore,
    private val pairedDeviceId: () -> String?,
    private val ownNumbers: () -> List<String>,
    private val api: GatewayApi? = null,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val pageSize: Int = PAGE,
    private val highWater: Int = HIGH_WATER,
) {
    private val mutex = Mutex()

    /** The new MMS since the last scan; null = nothing could be read (not paired / no READ_SMS). */
    suspend fun scanLive(): ScanResult? = mutex.withLock { withContext(io) {
        val deviceId = runCatching { pairedDeviceId() }.getOrNull() ?: return@withContext null
        if (!source.canRead()) return@withContext null
        val t = now()
        val cursor = cursors.liveDateMs() ?: (t - INITIAL_LOOKBACK_MS)
        val since = (cursor - LOOKBACK_MS).coerceAtLeast(0)
        var afterDate = -1L; var afterId = -1L; var added = 0; var newest = cursor
        var maxId = cursors.liveId() ?: -1L
        var pages = 0
        while (pages++ < MAX_LIVE_PAGES) {
            val heads = source.heads(since, afterDate, afterId, pageSize)
            if (heads.isEmpty()) break
            added += record(deviceId, heads, live = true, reconsider = false)
            heads.forEach { if (it.dateMs > newest) newest = it.dateMs; if (it.id > maxId) maxId = it.id }
            val last = heads.last(); afterDate = last.dateMs; afterId = last.id
            if (heads.size < pageSize) break
        }
        // M6: rows behind the date window (downloaded late, original date kept) are found by `_id`, which only grows. Seeded from the
        // date scan on the first run, so an old provider is never walked from the start. An unsupported provider (null) keeps the date window.
        val seeded = cursors.liveId()
        if (seeded != null) {
            var idPages = 0; var idAfter: Long = seeded
            while (idPages++ < MAX_LIVE_PAGES) {
                val heads = source.headsAfterId(idAfter, pageSize) ?: break
                if (heads.isEmpty()) break
                added += record(deviceId, heads, live = true, reconsider = false)
                heads.forEach { if (it.id > maxId) maxId = it.id }
                idAfter = heads.maxOf { it.id }
                if (heads.size < pageSize) break
            }
        }
        if (maxId >= 0 && maxId != seeded) cursors.saveLiveId(maxId)
        cursors.saveLive(newest.coerceAtMost(t + MAX_FUTURE_MS))
        val waiting = source.waitingNotifications(t - GIVE_UP_MS)
        if (added > 0) Log.i(TAG, "mms stored count=$added")
        ScanResult(added, waiting)
    } }

    /**
     * An MMS history run for [request] (the `sync` doorbell or the settings button). [drain] uploads what is queued (called when the outbox
     * is above the high-water mark); if that does not make room the run ends with [HistoryOutcome.Retry] and resumes from its saved position.
     */
    suspend fun scanHistory(request: HistoryRequest, isStopped: () -> Boolean = { false }, drain: suspend () -> Unit = {}): HistoryOutcome = mutex.withLock { withContext(io) {
        try { history(request, isStopped, drain) }
        catch (e: CancellationException) { throw e }
        catch (e: DeviceRemovedException) { HistoryOutcome.Done }
        catch (e: NotPairedException) { HistoryOutcome.Done }
        catch (e: PairingInvalidException) { HistoryOutcome.Done }
        catch (e: InsecureServerException) { HistoryOutcome.Done }
        catch (e: GatewayIoException) { HistoryOutcome.Retry }
    } }

    fun cancelHistory() = cursors.finishHistory()

    private suspend fun history(request: HistoryRequest, isStopped: () -> Boolean, drain: suspend () -> Unit): HistoryOutcome {
        val deviceId = runCatching { pairedDeviceId() }.getOrNull() ?: return HistoryOutcome.Done
        if (!source.canRead()) return HistoryOutcome.Done
        var p = cursors.progress()?.takeIf { it.request == request.wire } ?: when (val s = startOf(request)) {
            is Start.At -> MmsCursorStore.Progress(request.wire, s.sinceMs).also { cursors.saveProgress(it) }
            is Start.Stop -> return s.outcome
        }
        while (true) {
            if (isStopped()) return HistoryOutcome.Stopped
            val heads = source.heads(p.sinceMs, p.afterDateMs, p.afterId, pageSize)
            if (heads.isEmpty()) { cursors.finishHistory(); return HistoryOutcome.Done }
            val n = record(deviceId, heads, live = false, reconsider = true)
            val last = heads.last()
            p = p.copy(afterDateMs = last.dateMs, afterId = last.id, queued = p.queued + n)
            cursors.saveProgress(p)
            if (store.count() >= highWater) {
                drain()
                if (store.count() >= highWater) return HistoryOutcome.Retry
            }
        }
    }

    private sealed interface Start { data class At(val sinceMs: Long) : Start; data class Stop(val outcome: HistoryOutcome) : Start }

    private suspend fun startOf(request: HistoryRequest): Start {
        val t = now()
        return when (request) {
            is HistoryRequest.DaysBack -> Start.At(if (request.days == 0) 0L else t - request.days * HistorySync.DAY_MS)
            HistoryRequest.ServerCursor -> when (val c = try { api?.syncCursor() ?: CursorOutcome.Ok(null) } catch (e: GatewayIoException) { CursorOutcome.RetryLater(null) }) {
                // At least a week back: an MMS the server lacks may be older than its newest text. Known ones are skipped by the ledger.
                is CursorOutcome.Ok -> Start.At(minOf(c.maxTsMs?.let { (it - HistorySync.OVERLAP_MS).coerceAtLeast(0) } ?: (t - HistoryRequest.DEFAULT_DAYS * HistorySync.DAY_MS), t - WEEK_MS))
                is CursorOutcome.RateLimited -> Start.Stop(HistoryOutcome.RetryAfter((c.retryAfterS ?: InboundUploader.DEFAULT_RETRY_AFTER_S).coerceIn(InboundUploader.MIN_RETRY_AFTER_S, InboundUploader.MAX_RETRY_AFTER_S)))
                is CursorOutcome.RetryLater -> Start.Stop(HistoryOutcome.Retry)
                is CursorOutcome.Rejected -> Start.Stop(HistoryOutcome.Done)
            }
        }
    }

    /** Reads only the rows whose key is not known yet. */
    private fun record(deviceId: String, heads: List<MmsHead>, live: Boolean, reconsider: Boolean): Int {
        val fresh = heads.filterNot { store.isKnown(it.key, reconsider) }
        if (fresh.isEmpty()) return 0
        val own = runCatching { ownNumbers() }.getOrDefault(emptyList())
        val items = fresh.mapNotNull { h -> source.load(h.id)?.let { MmsMapper.assemble(it, own) } }
        return store.record(deviceId, items, live, reconsider)
    }

    companion object {
        const val PAGE = 50
        /** One live scan reads at most this many pages per query (the next scan continues): bounded work in a receiver or worker. */
        const val MAX_LIVE_PAGES = 40
        const val HIGH_WATER = 500
        /** A first-ever scan reads this far back (the push that woke us may be for an MMS a few minutes old). */
        const val INITIAL_LOOKBACK_MS = 60 * 60_000L
        /** The default app may finish downloading long after the notification: a row can appear with a date before the cursor. */
        const val LOOKBACK_MS = 35 * 60_000L
        const val GIVE_UP_MS = 24 * 60 * 60_000L
        const val WEEK_MS = 7 * 86_400_000L
        private const val MAX_FUTURE_MS = 86_400_000L
        private const val TAG = "GwMms"
    }
}
