package com.a42r.smsgateway.mms

import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.net.SignedJob
import com.a42r.smsgateway.sms.LimitVerdict
import com.a42r.smsgateway.sms.SendLimiter
import com.a42r.smsgateway.sms.SendOutcome
import com.a42r.smsgateway.sms.SmsSender
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/** The only code that touches `SmsManager.sendMultimediaMessage`, behind a seam so the JVM tests never can. */
interface MmsManagerGateway {
    fun hasSendPermission(): Boolean
    /** True if [subscriptionId] is an active subscription of this phone. */
    fun isValidSubscription(subscriptionId: Int): Boolean
    /** ISO-3166 country of the SIM that will send (null = unknown). */
    fun simCountryIso(subscriptionId: Int?): String?
    /** The SIM carrier's `maxMessageSize`; null = unknown. */
    fun carrierMaxBytes(subscriptionId: Int?): Int?
    /** Hands the encoded PDU in [pdu] to the platform; the single result goes to [com.a42r.smsgateway.sms.SmsResultReceiver] tagged with [jobId]. */
    fun send(jobId: String, subscriptionId: Int?, pdu: File)
    /** Takes back the read grants [send] gave on [pdu]'s Uri (least privilege, once the platform is done with it). Never throws. */
    fun revoke(pdu: File) {}
}

/** Files of in-progress MMS sends under one root (`files/mms-out`, the only directory the FileProvider exposes). Named by job id, never by content. */
class MmsFiles(val root: File, private val now: () -> Long = { System.currentTimeMillis() }) {
    private fun check(jobId: String): String { require(JOB_ID.matches(jobId)); return jobId }
    fun jobDir(jobId: String): File = File(root, check(jobId)).also { it.mkdirs() }
    fun pduFile(jobId: String): File = File(root.also { it.mkdirs() }, check(jobId) + ".pdu")
    fun deleteJob(jobId: String) {
        val id = runCatching { check(jobId) }.getOrNull() ?: return
        File(root, id).deleteRecursively(); File(root, "$id.pdu").delete()
    }
    /** Leftovers of dead runs (a crash, a lost callback): everything older than [maxAgeMs]. */
    fun sweep(maxAgeMs: Long = SWEEP_AGE_MS) {
        val limit = now() - maxAgeMs
        root.listFiles()?.filter { it.lastModified() < limit }?.forEach { it.deleteRecursively() }
    }
    companion object { val JOB_ID = Regex("[A-Za-z0-9_-]{1,64}"); const val SWEEP_AGE_MS = 60 * 60_000L }
}

/** Lets the sending worker wait (bounded) for the platform's callback, which arrives in the receiver, possibly in the same process. */
class MmsResultBus {
    private val waiting = ConcurrentHashMap<String, CompletableDeferred<Unit>>()
    fun register(jobId: String): CompletableDeferred<Unit> = CompletableDeferred<Unit>().also { waiting[jobId] = it }
    fun complete(jobId: String) { waiting.remove(jobId)?.complete(Unit) }
    fun forget(jobId: String) { waiting.remove(jobId) }
}

/** `SmsManager.MMS_ERROR_*` as stable, non-sensitive reasons (literals so the JVM tests need no framework). */
object MmsResultCodes {
    const val RESULT_OK = -1
    fun reason(code: Int): String = when (code) {
        1 -> "mms_error_unspecified"
        2 -> "mms_error_invalid_apn"
        3 -> "mms_error_unable_connect_mms"
        4 -> "mms_error_http_failure"
        5 -> "mms_error_io_error"
        6 -> "mms_error_retry"
        7 -> "mms_error_configuration_error"
        8 -> "mms_error_no_data_network"
        9 -> "mms_error_invalid_subscription_id"
        10 -> "mms_error_inactive_subscription"
        11 -> "mms_error_data_disabled"
        12 -> "mms_error_mms_disabled_by_carrier"
        else -> "mms_error_$code"
    }
}

/**
 * The platform's one MMS result: RESULT_OK means the MMSC answered with an m-send-conf (bytes in `EXTRA_MMS_DATA`). A readable send-conf
 * with a Response-Status other than OK is a rejection (`mms_rejected_<status>`); an OK without a readable conf is still sent (the platform
 * only reports OK for an accepted message). Anything else is `mms_error_<name>`. Idempotent; works in a fresh process after a crash.
 */
class MmsResultHandler(private val ledger: JobLedger, private val files: MmsFiles, private val bus: MmsResultBus, private val revoke: (File) -> Unit = {}) {
    /** True if a report should be queued (the job now has a result to tell the server). */
    fun onResult(jobId: String, resultCode: Int, data: ByteArray?): Boolean {
        val rec = if (resultCode == MmsResultCodes.RESULT_OK) when (val conf = SendConfParser.parse(data)) {
            is SendConf.Parsed -> if (conf.ok) ledger.applyMmsResult(jobId, true, null, conf.messageId) else ledger.applyMmsResult(jobId, false, "mms_rejected_${conf.status}", null)
            SendConf.Malformed -> ledger.applyMmsResult(jobId, true, null, null)
        } else ledger.applyMmsResult(jobId, false, MmsResultCodes.reason(resultCode), null)
        if (MmsFiles.JOB_ID.matches(jobId)) runCatching { revoke(files.pduFile(jobId)) }
        files.deleteJob(jobId)
        bus.complete(jobId)
        return rec?.desired != null
    }
}

/**
 * Sends one MMS job, preserving the at-most-once rule (spec 6, base spec 14a):
 * DOWNLOADING (nothing handed to the radio: any failure or crash is a safe `failed`) -> STARTED written durably -> the platform call ->
 * DISPATCHED -> the single callback. A crash after STARTED is NEVER retried: the marker stays, nothing is reported, the server's lease
 * expiry makes the job `unknown`, and a late callback still reports the truth. At most one MMS is in flight: the next waits (bounded)
 * for the result of this one. Message content (text, subject, attachment names, bytes) is never logged.
 */
class MmsSendRunner(
    private val api: MmsApi,
    private val gateway: MmsManagerGateway,
    private val ledger: JobLedger,
    private val limiter: SendLimiter,
    private val settings: MmsSettings,
    private val files: MmsFiles,
    private val bus: MmsResultBus,
    private val state: GatewayState? = null,
    private val newTransactionId: () -> String = { "T" + java.util.UUID.randomUUID().toString().replace("-", "").take(15) },
    private val resultWaitMs: Long = RESULT_WAIT_MS,
) {
    /** Start of every send run: an MMS that was still downloading when its process died never reached the radio; stale files go. */
    fun recover() {
        for (rec in ledger.interruptedDownloads()) { ledger.failInterrupted(rec.jobId); files.deleteJob(rec.jobId); state?.count("mms_interrupted_before_send") }
        runCatching { files.sweep() }
    }

    suspend fun send(job: SignedJob): SendOutcome {
        if (ledger.exists(job.jobId)) return SendOutcome.AlreadyStarted
        if (!MmsFiles.JOB_ID.matches(job.jobId)) return reject(job, "invalid_job")
        if (!settings.sendEnabled) return reject(job, "mms_disabled")
        if (!SmsSender.E164.matches(job.to)) return reject(job, "invalid_number")
        if (!gateway.hasSendPermission()) return reject(job, "permission_denied")
        job.simSubscriptionId?.let { if (!gateway.isValidSubscription(it)) return reject(job, "invalid_subscription") }
        val atts = job.attachments
        if (atts.size > MmsLimits.MAX_ATTACHMENTS) return reject(job, "too_many_attachments")
        if (job.text.isBlank() && atts.isEmpty()) return reject(job, "empty_text")
        val limit = MmsLimits.plausible(gateway.carrierMaxBytes(job.simSubscriptionId)) ?: MmsLimits.FALLBACK_BYTES
        if (estimate(job) > limit) return reject(job, "mms_too_large")       // before downloading anything
        when (val v = limiter.reserve(job.to, 1, gateway.simCountryIso(job.simSubscriptionId))) {
            is LimitVerdict.Denied -> { ledger.fail(job.jobId, "limit_exceeded", job.leaseExpires); Log.d(TAG, "mms refused by phone limits: ${v.detail}"); return SendOutcome.LimitExceeded(v.detail) }
            LimitVerdict.Allowed -> {}
        }
        if (!ledger.startMms(job.jobId, job.leaseExpires)) return if (ledger.exists(job.jobId)) SendOutcome.AlreadyStarted else SendOutcome.StorageFailed

        // ---- DOWNLOADING: nothing is handed to the radio before the PDU exists and the STARTED marker is on disk ----
        val pdu = try { buildPdu(job, limit) }
        catch (e: CancellationException) {
            // Stopped (constraint lost, the expedited window over) while downloading: nothing reached the radio, so this is a safe
            // `failed` now, in THIS process (a later run of the same process would never pick the marker up, and the lease would lapse
            // into `unknown` for a message that certainly never left). Under NonCancellable: the coroutine is already cancelled.
            withContext(NonCancellable) {
                runCatching { ledger.failInterrupted(job.jobId) }; runCatching { files.deleteJob(job.jobId) }
                runCatching { state?.count("mms_interrupted_before_send") }
            }
            throw e
        }
        catch (e: PrepareFailed) { return cleanFail(job, e.reason) }
        catch (e: Exception) { return cleanFail(job, if (e is java.io.IOException || e is com.a42r.smsgateway.net.GatewayIoException || e is com.a42r.smsgateway.net.PairingInvalidException) "attachment_download_failed" else "encode_failed") }

        if (!ledger.markStarted(job.jobId)) { files.deleteJob(job.jobId); return SendOutcome.StorageFailed }
        val waiting = bus.register(job.jobId)
        try {
            gateway.send(job.jobId, job.simSubscriptionId, pdu)
        } catch (e: SecurityException) { bus.forget(job.jobId); gateway.revoke(pdu); files.deleteJob(job.jobId); return failed(job, "permission_denied") }
        catch (e: Exception) { bus.forget(job.jobId); gateway.revoke(pdu); files.deleteJob(job.jobId); return failed(job, "send_exception") }       // never retried: the job id stays marked
        // Handed to the platform: from here a stop leaves the job STARTED/DISPATCHED (sent-unknown), never `failed`.
        ledger.markDispatched(job.jobId)
        try { withTimeoutOrNull(resultWaitMs) { waiting.await() } } finally { bus.forget(job.jobId) }     // no entry left behind on a timeout
        return SendOutcome.Dispatched(1)
    }

    private class PrepareFailed(val reason: String) : Exception(reason, null, false, false)

    /** Downloads and verifies every attachment, encodes the PDU, writes it to its file and deletes the downloads. Throws [PrepareFailed] with the reason. */
    private suspend fun buildPdu(job: SignedJob, limit: Int): File {
        val dir = files.jobDir(job.jobId)
        try {
            val media = ArrayList<MmsMediaPart>(job.attachments.size)
            job.attachments.forEachIndexed { i, a ->
                val dest = File(dir, "att_$i")
                val out = api.downloadAttachment(job.jobId, a.id, dest, a.size)
                val ok = out is DownloadOutcome.Ok && out.size == a.size && out.sha256Hex.equals(a.sha256, ignoreCase = true)
                if (!ok) throw PrepareFailed("attachment_download_failed")
                media += MmsMediaPart(a.contentType, a.name, dest.readBytes())
            }
            val bytes = MmsPduEncoder.encode(MmsSendSpec(job.to, job.subject, job.text, media, newTransactionId()))
            if (bytes.size > limit) throw PrepareFailed("mms_too_large")
            return files.pduFile(job.jobId).also { it.writeBytes(bytes) }
        } finally { dir.deleteRecursively() }           // the PDU holds everything now
    }

    /** Declared sizes + text + a rough PDU overhead: the cheap check before any byte is downloaded. */
    private fun estimate(job: SignedJob): Long =
        job.attachments.sumOf { it.size } + job.text.toByteArray(Charsets.UTF_8).size + (job.subject?.toByteArray(Charsets.UTF_8)?.size ?: 0) + OVERHEAD_BYTES

    private fun reject(job: SignedJob, reason: String): SendOutcome {
        ledger.fail(job.jobId, reason, job.leaseExpires); Log.d(TAG, "mms rejected: $reason"); return SendOutcome.Rejected(reason)
    }

    private fun failed(job: SignedJob, reason: String): SendOutcome {
        ledger.fail(job.jobId, reason, job.leaseExpires); Log.d(TAG, "mms failed: $reason"); return SendOutcome.Failed(reason)
    }

    private fun cleanFail(job: SignedJob, reason: String): SendOutcome { files.deleteJob(job.jobId); return failed(job, reason) }

    companion object {
        const val OVERHEAD_BYTES = 2048L
        const val RESULT_WAIT_MS = 120_000L
        private const val TAG = "GwMms"
    }
}
