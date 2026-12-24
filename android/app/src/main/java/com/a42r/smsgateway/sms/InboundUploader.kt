package com.a42r.smsgateway.sms

import android.util.Log
import com.a42r.smsgateway.db.OutboxEntity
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

sealed interface UploadOutcome {
    /** Nothing left, or stopped for a reason retrying now cannot fix (shown on the Messages page; the next trigger tries again). */
    object Done : UploadOutcome
    /** Transient (5xx, network, generic 401): WorkManager exponential backoff. Every message stays in the outbox. */
    object Retry : UploadOutcome
    /** 429: one delayed follow-up after the server's Retry-After (bounded), never a hot loop. */
    data class RetryAfter(val seconds: Long) : UploadOutcome
}

/** Shared server limits for `POST /api/v1/device/messages` (docs/api.md, server smsgw/messages.py). */
object MessageLimits {
    const val MAX_BATCH = 100
    const val MAX_BODY_CHARS = 5_000
    const val MAX_SENDER_CHARS = 64
    private val E164 = Regex("^\\+[0-9]{2,15}$")

    /** Null when the server would accept it; otherwise the reason it can never be stored as is. */
    fun problem(direction: String, address: String, body: String): String? = when {
        body.length > MAX_BODY_CHARS -> "too_long"
        address.isBlank() -> "bad_address"
        direction == "in" && address.trim().length > MAX_SENDER_CHARS && !E164.matches(address.trim()) -> "bad_address"
        else -> null
    }
}

/**
 * Drains the outbox to the paired server: oldest first, batches of at most 100, deleting only what the server acknowledged.
 * At-least-once: the server de-duplicates by `device_msg_id`, so any resend (retry, crash, reboot) is harmless.
 *  - 2xx: ack the listed ids (a 2xx that acknowledges none of the batch stops with Retry: no loop).  409: duplicate = success.
 *  - 422 with `messages[i]`: that one message is parked (content deleted, counted, shown), the rest goes on; without an index the
 *    batch is parked.  413: the batch is halved for the rest of the run, a single message that is still too large is parked.
 *  - 429: RetryAfter (30 s..1 h, default 2 min).  5xx / network: Retry.  Other 4xx: Done with the code shown, messages kept.
 *  - 401 device_unknown/device_revoked: the shared handler already wiped everything (outbox included): Done.
 *    Any other 401: Retry later, never a wipe.
 * Runs are serialised. Logs carry counts and codes only.
 */
class InboundUploader(
    private val api: GatewayApi,
    private val outbox: InboundOutbox,
    private val status: InboundStatusStore,
    private val pairedDeviceId: () -> String?,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val io: CoroutineDispatcher = Dispatchers.IO,
) {
    private val mutex = Mutex()

    suspend fun run(): UploadOutcome = mutex.withLock { withContext(io) { drain() } }

    private suspend fun drain(): UploadOutcome {
        val deviceId = runCatching { pairedDeviceId() }.getOrNull() ?: return UploadOutcome.Done
        var limit = MessageLimits.MAX_BATCH
        var sent = 0
        repeat(MAX_ROUNDS) {
            val batch = outbox.pending(deviceId, limit)
            if (batch.isEmpty()) {
                if (sent > 0) Log.i(TAG, "inbound uploaded count=$sent")
                status.recordUpload(true, null); status.clearDeferral()
                return UploadOutcome.Done
            }
            val bad = batch.mapNotNull { r -> MessageLimits.problem(r.direction, r.address, r.body)?.let { r.key to it } }
            if (bad.isNotEmpty()) {
                bad.groupBy({ it.second }, { it.first }).forEach { (reason, keys) -> outbox.park(keys, reason) }
                Log.i(TAG, "inbound parked before upload count=${bad.size}")
                return@repeat
            }
            val out = try { api.uploadMessages(batch.map(::item)) }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { return UploadOutcome.Done }
            catch (e: PairingInvalidException) { return fail("unauthorized", UploadOutcome.Retry) }
            catch (e: NotPairedException) { return UploadOutcome.Done }
            catch (e: InsecureServerException) { return fail("insecure_server", UploadOutcome.Done) }
            catch (e: GatewayIoException) { MessagesOutcome.RetryLater(null) }
            when (out) {
                is MessagesOutcome.Ok -> {
                    val keys = batch.map { it.key }.toSet()
                    val acked = out.acked.filter { it in keys }
                    if (acked.isEmpty()) return fail("not_acknowledged", UploadOutcome.Retry)
                    outbox.ack(acked); sent += acked.size
                }
                MessagesOutcome.Duplicate -> { outbox.ack(batch.map { it.key }); sent += batch.size }
                is MessagesOutcome.Invalid -> {
                    val code = out.code?.take(32) ?: "invalid"
                    val idx = out.index
                    if (idx != null && idx in batch.indices) outbox.park(listOf(batch[idx].key), code) else outbox.park(batch.map { it.key }, code)
                    Log.i(TAG, "inbound refused by server code=$code")
                }
                MessagesOutcome.TooLarge -> if (batch.size > 1) limit = batch.size / 2 else outbox.park(listOf(batch[0].key), "too_large")
                is MessagesOutcome.RateLimited -> {
                    val s = (out.retryAfterS ?: DEFAULT_RETRY_AFTER_S).coerceIn(MIN_RETRY_AFTER_S, MAX_RETRY_AFTER_S)
                    status.deferUploads(now() + s * 1000)
                    return fail("rate_limited", UploadOutcome.RetryAfter(s))
                }
                is MessagesOutcome.Rejected -> return fail("http_${out.http}", UploadOutcome.Done)
                is MessagesOutcome.RetryLater -> return fail(out.http?.let { "server_$it" } ?: "network", UploadOutcome.Retry)
            }
        }
        return UploadOutcome.Retry         // a very long backlog: continue in a fresh run
    }

    private fun fail(code: String, outcome: UploadOutcome): UploadOutcome {
        status.recordUpload(false, code)
        Log.i(TAG, "inbound upload stopped code=$code")
        return outcome
    }

    private fun item(r: OutboxEntity) = UploadItem(r.key, r.direction, r.address, r.body, r.subId, r.tsMs)

    companion object {
        const val MIN_RETRY_AFTER_S = 30L
        const val MAX_RETRY_AFTER_S = 3_600L
        const val DEFAULT_RETRY_AFTER_S = 120L
        /** 200 batches = 20 000 messages per run, more than the outbox cap. */
        private const val MAX_ROUNDS = 200
        private const val TAG = "GwInbound"
    }
}
