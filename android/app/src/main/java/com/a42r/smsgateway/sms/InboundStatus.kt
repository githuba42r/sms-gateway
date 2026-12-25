package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.KeyValueStore
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

enum class InboundState { Pending, Uploaded, NotUploaded }

/** The newest live-received message for the main screen: when it arrived and whether it reached the server. No content. */
data class LastInbound(val timeMs: Long, val state: InboundState)

data class UploadStatus(val timeMs: Long, val ok: Boolean, val error: String?)

/** A history upload in progress: keyset position (date, _id) of the last uploaded row. [gen] ties it to one run (see cancel). */
@Serializable
data class HistoryProgress(
    val request: String, val sinceMs: Long, val afterDateMs: Long = -1, val afterId: Long = -1,
    val uploaded: Int = 0, val skipped: Int = 0, val startedMs: Long = 0, val gen: Long = 0,
)

@Serializable
data class HistoryResult(val timeMs: Long, val uploaded: Int, val skipped: Int, val error: String? = null, val cancelled: Boolean = false)

/**
 * Non-content state of the inbound path, in the plain `gw_state` prefs (keys `in_*`, so GatewayState.clear() forgets them too):
 * the main screen's last-received line, upload status, parked/dropped counters, and the history-upload progress and result.
 * The newest message is referred to by its opaque outbox row id only (never its key, which is a hash of the content); its line moves
 * from Pending to a final state once and never back.
 */
class InboundStatusStore(private val kv: KeyValueStore, private val now: () -> Long = { System.currentTimeMillis() }) {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }

    // ---- last received (main screen) ----
    fun noteReceived(row: Long) = synchronized(lock) {
        kv.remove(LEGACY_LAST_KEY)
        kv.put(LAST_ROW, row.toString()); kv.put(LAST_MS, now().toString()); kv.put(LAST_STATE, InboundState.Pending.name)
    }
    /** Only from Pending: a row id SQLite reuses later can never rewrite a finished line. */
    fun noteState(rows: Collection<Long>, state: InboundState) = synchronized(lock) {
        if (kv.get(LAST_STATE) != InboundState.Pending.name) return
        val last = kv.get(LAST_ROW)?.toLongOrNull() ?: return
        if (last in rows) kv.put(LAST_STATE, state.name)
    }
    fun lastInbound(): LastInbound? = synchronized(lock) {
        val ms = kv.get(LAST_MS)?.toLongOrNull() ?: return null
        LastInbound(ms, kv.get(LAST_STATE)?.let { s -> InboundState.values().firstOrNull { it.name == s } } ?: InboundState.Pending)
    }

    // ---- upload status and counters ----
    fun recordUpload(ok: Boolean, error: String?) = synchronized(lock) {
        kv.put(UP_MS, now().toString()); kv.put(UP_OK, if (ok) "1" else "0"); if (error == null) kv.remove(UP_ERR) else kv.put(UP_ERR, error.take(40))
    }
    fun lastUpload(): UploadStatus? = synchronized(lock) {
        val ms = kv.get(UP_MS)?.toLongOrNull() ?: return null
        UploadStatus(ms, kv.get(UP_OK) == "1", kv.get(UP_ERR))
    }
    fun addParked(n: Int, reason: String) = synchronized(lock) { kv.put(PARKED, (parkedTotal + n).toString()); recordUpload(false, reason) }
    val parkedTotal: Int get() = kv.get(PARKED)?.toIntOrNull() ?: 0
    fun addDropped(n: Int) = synchronized(lock) {
        kv.put(DROPPED, (droppedTotal + n).toString()); kv.put(DROPPED_UNSEEN, (droppedUnseen + n).toString())
    }
    val droppedTotal: Int get() = kv.get(DROPPED)?.toIntOrNull() ?: 0
    val droppedUnseen: Int get() = kv.get(DROPPED_UNSEEN)?.toIntOrNull() ?: 0
    fun dismissDropped() { kv.remove(DROPPED_UNSEEN) }

    /** The server answered 429: no new upload run before [untilMs] (the delayed retry is already queued). */
    fun deferUploads(untilMs: Long) { kv.put(RETRY_UNTIL, untilMs.toString()) }
    fun clearDeferral() { if (kv.get(RETRY_UNTIL) != null) kv.remove(RETRY_UNTIL) }
    fun uploadDeferred(nowMs: Long = now()): Boolean = (kv.get(RETRY_UNTIL)?.toLongOrNull() ?: Long.MIN_VALUE) > nowMs

    // ---- history upload ----
    val generation: Long get() = kv.get(GEN)?.toLongOrNull() ?: 0

    /** A new run: a new generation (a still-running older run can no longer write), fresh progress. */
    fun beginHistory(request: HistoryRequest, sinceMs: Long): HistoryProgress = synchronized(lock) {
        val gen = generation + 1
        kv.put(GEN, gen.toString())
        HistoryProgress(request.wire, sinceMs, startedMs = now(), gen = gen).also { kv.put(PROGRESS, json.encodeToString(HistoryProgress.serializer(), it)) }
    }
    fun historyProgress(): HistoryProgress? = kv.get(PROGRESS)?.let { runCatching { json.decodeFromString(HistoryProgress.serializer(), it) }.getOrNull() }

    /** False (and nothing written) if the run was cancelled or superseded meanwhile. */
    fun saveProgress(p: HistoryProgress): Boolean = synchronized(lock) {
        if (p.gen != generation) return false
        kv.put(PROGRESS, json.encodeToString(HistoryProgress.serializer(), p))
    }
    fun finishHistory(p: HistoryProgress, error: String?): Boolean = synchronized(lock) {
        if (p.gen != generation) return false
        kv.remove(PROGRESS); writeResult(HistoryResult(now(), p.uploaded, p.skipped, error))
        if (error == null && p.sinceMs == 0L) kv.put(FULL, now().toString())
        true
    }
    /**
     * A run over everything (since 0) finished without error in this pairing (Task 57). Until then the web Resync uploads
     * everything too; afterwards it goes by the server's cursor. Cleared with the other `in_*` keys by every wipe.
     */
    val fullHistoryDone: Boolean get() = kv.get(FULL) != null
    /** A failure before any progress existed (no permission, cursor refused). Leaves a running run alone. */
    fun recordHistoryError(error: String) = synchronized(lock) {
        if (kv.get(PROGRESS) == null) writeResult(HistoryResult(now(), 0, 0, error))
    }
    fun cancelHistory() = synchronized(lock) {
        val p = historyProgress()
        kv.put(GEN, (generation + 1).toString()); kv.remove(PROGRESS)
        writeResult(HistoryResult(now(), p?.uploaded ?: 0, p?.skipped ?: 0, null, cancelled = true))
    }
    fun historyResult(): HistoryResult? = kv.get(RESULT)?.let { runCatching { json.decodeFromString(HistoryResult.serializer(), it) }.getOrNull() }
    private fun writeResult(r: HistoryResult) { kv.put(RESULT, json.encodeToString(HistoryResult.serializer(), r)) }

    /** Every wipe. The generation moves on (it is not reset), so a run of the old pairing can never write again. */
    fun clear() = synchronized(lock) {
        val next = generation + 1
        kv.keys().filter { it.startsWith(PREFIX) }.forEach { kv.remove(it) }
        kv.put(GEN, next.toString())
    }

    private companion object {
        const val PREFIX = "in_"
        const val LEGACY_LAST_KEY = "in_last_key"; const val LAST_ROW = "in_last_row"; const val RETRY_UNTIL = "in_retry_until"; const val LAST_MS = "in_last_ms"; const val LAST_STATE = "in_last_state"
        const val UP_MS = "in_up_ms"; const val UP_OK = "in_up_ok"; const val UP_ERR = "in_up_err"
        const val PARKED = "in_parked"; const val DROPPED = "in_dropped"; const val DROPPED_UNSEEN = "in_dropped_unseen"
        const val GEN = "in_hist_gen"; const val PROGRESS = "in_hist_progress"; const val RESULT = "in_hist_result"; const val FULL = "in_hist_full_ms"
    }
}
