package com.a42r.smsgateway.data

import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.sms.SmsResultCodes
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

enum class PartKind { SENT, DELIVERED }

/**
 * One send job as the phone sees it. [parts] holds one char per SMS part: '-' pending, 'S' sent, 'D' delivered, 'F' failed.
 *
 * Lifecycle (the at-most-once marker): [start] (phase STARTED, durable) -> SmsManager call -> [markDispatched]
 * (DISPATCHED) -> per-part callbacks via [applyPart] -> aggregate [desired] -> reported to the server ([markReported]).
 * A record that is still STARTED after a restart means the process died around the SmsManager call: the job is never
 * re-sent, it is failed with reason "interrupted" ([fail]) if the lease is still valid, otherwise [abandon]ed.
 */
@Serializable
data class JobRecord(
    val jobId: String,
    val leaseExpires: Long,
    val total: Int,
    val parts: String,
    val phase: String,            // STARTED | DISPATCHED | DONE
    val startedAt: Long,
    val desired: String? = null,  // sent | delivered | failed
    val reason: String? = null,
    val reported: String? = null,
) {
    fun segments(): Segments = Segments(total, parts.count { it == 'S' }, parts.count { it == 'D' }, parts.count { it == 'F' })
}

class JobLedger(private val kv: KeyValueStore, private val now: () -> Long = { System.currentTimeMillis() / 1000 }) {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }
    private fun key(id: String) = "job.$id"

    fun get(jobId: String): JobRecord? = kv.get(key(jobId))?.let { runCatching { json.decodeFromString<JobRecord>(it) }.getOrNull() }
    fun exists(jobId: String) = kv.get(key(jobId)) != null
    private fun put(r: JobRecord) = kv.put(key(r.jobId), json.encodeToString(JobRecord.serializer(), r))
    private fun all(): List<JobRecord> = kv.keys().filter { it.startsWith("job.") }.mapNotNull { get(it.removePrefix("job.")) }
    fun size() = kv.keys().count { it.startsWith("job.") }

    /** Write the durable marker. False (and nothing written) if the job id already has a record. */
    fun start(jobId: String, total: Int, leaseExpires: Long): Boolean = synchronized(lock) {
        if (exists(jobId)) return false
        put(JobRecord(jobId, leaseExpires, total, "-".repeat(total), "STARTED", now()))
        prune()
        true
    }

    fun markDispatched(jobId: String) = update(jobId) { if (it.phase == "STARTED") it.copy(phase = "DISPATCHED") else it }

    /** Record a terminal failure (creating the record if needed); queues a `failed` report. */
    fun fail(jobId: String, reason: String, leaseExpires: Long = 0) = synchronized(lock) {
        val r = get(jobId) ?: JobRecord(jobId, leaseExpires, 0, "", "DONE", now())
        put(r.copy(phase = "DONE", desired = "failed", reason = reason))
    }

    /** Give up on a job without reporting anything (lease already over). */
    fun abandon(jobId: String) = update(jobId) { it.copy(phase = "DONE", desired = null) }

    fun applyPart(jobId: String, kind: PartKind, index: Int, resultCode: Int): JobRecord? = synchronized(lock) {
        val r = get(jobId) ?: return null
        if (index !in r.parts.indices) return r
        val ok = resultCode == RESULT_OK
        val cur = r.parts[index]
        val next = when {
            cur == 'F' -> 'F'
            !ok -> 'F'
            kind == PartKind.SENT -> if (cur == '-') 'S' else cur
            else -> 'D'
        }
        val reason = when {
            cur == 'F' || ok -> r.reason
            kind == PartKind.SENT -> SmsResultCodes.reason(resultCode)
            else -> "delivery_failed"
        }
        val parts = r.parts.replaceRange(index, index + 1, next.toString())
        val desired = when {
            parts.contains('F') -> "failed"
            parts.isNotEmpty() && parts.all { it == 'D' } -> "delivered"
            parts.isNotEmpty() && parts.all { it == 'S' || it == 'D' } -> "sent"
            else -> r.desired
        }
        val out = r.copy(parts = parts, desired = desired, reason = reason, phase = if (desired == "failed") "DONE" else r.phase)
        put(out); out
    }

    fun pendingReports(): List<JobRecord> = all().filter { it.desired != null && it.desired != it.reported }.sortedBy { it.startedAt }
    fun interrupted(): List<JobRecord> = all().filter { it.phase == "STARTED" }
    fun markReported(jobId: String, state: String) = update(jobId) { it.copy(reported = state) }

    private fun update(jobId: String, f: (JobRecord) -> JobRecord) = synchronized(lock) { get(jobId)?.let { put(f(it)) }; Unit }

    private fun prune() {
        val recs = all()
        if (recs.size <= MAX) return
        recs.sortedBy { it.startedAt }.take(recs.size - KEEP).forEach { kv.remove(key(it.jobId)) }
    }

    private companion object { const val MAX = 250; const val KEEP = 200; const val RESULT_OK = -1 }
}
