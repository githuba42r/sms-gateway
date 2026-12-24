package com.a42r.smsgateway.data

import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.sms.DeliveryClass
import com.a42r.smsgateway.sms.SmsResultCodes
import com.a42r.smsgateway.sms.SmsStatusReport
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

enum class PartKind { SENT, DELIVERED }

/**
 * One send job as the phone sees it. [parts] holds one char per SMS part: '-' pending, 'S' sent, 'D' delivered, 'F' failed.
 *
 * Lifecycle (the at-most-once marker): [start] (phase STARTED, durable) -> SmsManager call -> [markDispatched]
 * (DISPATCHED) -> per-part callbacks via [applyPart] -> aggregate [desired] -> reported to the server ([markReported]).
 * A record that is still STARTED and was written by ANOTHER process run (see [runId]) means the process died around the
 * SmsManager call: the SMS may or may not have left, so the job is never re-sent and NOTHING is reported ([abandon]); the
 * server turns the lapsed lease into `unknown` (spec 14a). STARTED records of the current run belong to a live worker.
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
    /** Process run that wrote the marker ("" = written before run ids existed, so always another run). */
    val runId: String = "",
) {
    fun segments(): Segments = Segments(total, parts.count { it == 'S' }, parts.count { it == 'D' }, parts.count { it == 'F' })
}

class JobLedger(
    private val kv: KeyValueStore,
    val runId: String = PROCESS_RUN_ID,
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }
    private fun key(id: String) = "job.$id"

    fun get(jobId: String): JobRecord? = kv.get(key(jobId))?.let { runCatching { json.decodeFromString<JobRecord>(it) }.getOrNull() }
    fun exists(jobId: String) = kv.get(key(jobId)) != null
    private fun put(r: JobRecord): Boolean = kv.put(key(r.jobId), json.encodeToString(JobRecord.serializer(), r))
    private fun all(): List<JobRecord> = kv.keys().filter { it.startsWith("job.") }.mapNotNull { get(it.removePrefix("job.")) }
    fun size() = kv.keys().count { it.startsWith("job.") }

    /** Write the durable marker. False (the caller must NOT send) if the job id already has a record or the commit failed. */
    fun start(jobId: String, total: Int, leaseExpires: Long): Boolean = synchronized(lock) {
        if (exists(jobId)) return false
        if (!put(JobRecord(jobId, leaseExpires, total, "-".repeat(total), "STARTED", now(), runId = runId))) return false
        prune()
        true
    }

    fun markDispatched(jobId: String) = update(jobId) { if (it.phase == "STARTED") it.copy(phase = "DISPATCHED") else it }

    /** Record a terminal failure (creating the record if needed); queues a `failed` report. */
    fun fail(jobId: String, reason: String, leaseExpires: Long = 0) = synchronized(lock) {
        val r = get(jobId) ?: JobRecord(jobId, leaseExpires, 0, "", "DONE", now())
        put(r.copy(phase = "DONE", desired = "failed", reason = reason))
    }

    /**
     * An interrupted STARTED marker. If no part callback ever arrived (all '-') the SMS may or may not have left: give up without
     * reporting anything. If any callback did arrive the SMS was handed to the radio: keep the parts and any known result (it is
     * reported as usual) and mark it DISPATCHED so it is no longer "interrupted".
     */
    fun abandon(jobId: String) = update(jobId) {
        when {
            it.phase != "STARTED" -> it
            it.parts.all { c -> c == '-' } -> it.copy(phase = "DONE", desired = null)
            else -> it.copy(phase = "DISPATCHED")
        }
    }

    /**
     * [tpStatus] is the TP-ST octet of a delivery status report (delivered < 0x20, 0x20..0x3F still trying = ignored,
     * >= 0x40 permanent failure); null (no pdu) falls back to the result code alone.
     */
    fun applyPart(jobId: String, kind: PartKind, index: Int, resultCode: Int, tpStatus: Int? = null): JobRecord? = synchronized(lock) {
        val r = get(jobId) ?: return null
        if (index !in r.parts.indices) return r
        val cls = if (kind == PartKind.DELIVERED && tpStatus != null) SmsStatusReport.classify(tpStatus) else null
        if (cls == DeliveryClass.PENDING) return r
        val ok = resultCode == RESULT_OK && cls != DeliveryClass.FAILED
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
    /** STARTED markers written by another process run (the live run's own are in flight, not interrupted). */
    fun interrupted(): List<JobRecord> = all().filter { it.phase == "STARTED" && it.runId != runId }

    /** Unpair: forget every job (and with it any report still waiting for the old server). */
    fun clear() = synchronized(lock) { kv.keys().filter { it.startsWith("job.") }.forEach { kv.remove(it) } }
    fun markReported(jobId: String, state: String) = update(jobId) { it.copy(reported = state) }

    private fun update(jobId: String, f: (JobRecord) -> JobRecord) { synchronized(lock) { get(jobId)?.let { put(f(it)) } } }

    private fun prune() {
        val recs = all()
        if (recs.size <= MAX) return
        recs.sortedBy { it.startedAt }.take(recs.size - KEEP).forEach { kv.remove(key(it.jobId)) }
    }

    companion object {
        private const val MAX = 250; private const val KEEP = 200; private const val RESULT_OK = -1
        /** One id per process lifetime: markers stamped with it belong to workers that are still alive. */
        val PROCESS_RUN_ID: String = java.util.UUID.randomUUID().toString()
    }
}
