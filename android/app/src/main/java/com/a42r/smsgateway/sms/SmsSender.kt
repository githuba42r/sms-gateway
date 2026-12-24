package com.a42r.smsgateway.sms

import android.util.Log
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.net.SignedJob

/** The only code that touches SmsManager, behind a seam so the JVM tests never can. */
interface SmsManagerGateway {
    fun hasSendPermission(): Boolean
    /** Split with the SmsManager of the job's own subscription ([subscriptionId] null = the default SIM). */
    fun divide(subscriptionId: Int?, text: String): List<String>
    /** True if [subscriptionId] is an active subscription of this phone (unknown ids must not silently fall back to another SIM). */
    fun isValidSubscription(subscriptionId: Int): Boolean
    /** ISO-3166 country of the SIM that will send (null = unknown). */
    fun simCountryIso(subscriptionId: Int?): String?
    /** Queue a multipart send; per-part sent/delivery callbacks go to [SmsResultReceiver] tagged with [jobId]. */
    fun sendMultipart(jobId: String, subscriptionId: Int?, to: String, parts: List<String>)
}

sealed interface SendOutcome {
    data class Dispatched(val parts: Int) : SendOutcome
    /** Not sent; the job is recorded failed with [reason] and a report is queued. */
    data class Rejected(val reason: String) : SendOutcome
    data class Failed(val reason: String) : SendOutcome
    /** Refused by the phone's own limits (never sent); the job is recorded failed with reason `limit_exceeded`. [detail] is for the UI. */
    data class LimitExceeded(val detail: String) : SendOutcome
    /** The durable marker could not be committed: nothing was sent. */
    object StorageFailed : SendOutcome
    /** A marker already exists: never send again. */
    object AlreadyStarted : SendOutcome
}

/**
 * At-most-once: the durable marker is written BEFORE SmsManager is called and is never removed, so a job id can be
 * sent at most once on this phone whatever crashes or is pulled twice.
 */
class SmsSender(private val gateway: SmsManagerGateway, private val ledger: JobLedger, private val limiter: SendLimiter) {

    fun send(job: SignedJob): SendOutcome {
        if (ledger.exists(job.jobId)) return SendOutcome.AlreadyStarted
        if (job.text.isBlank()) return reject(job, "empty_text")
        if (!E164.matches(job.to)) return reject(job, "invalid_number")
        if (!gateway.hasSendPermission()) return reject(job, "permission_denied")
        job.simSubscriptionId?.let { if (!gateway.isValidSubscription(it)) return reject(job, "invalid_subscription") }
        if (SmsSegments.count(job.text).parts > SendLimiter.MAX_PARTS) return limit(job, "parts")     // before asking SmsManager
        val parts = try { gateway.divide(job.simSubscriptionId, job.text) } catch (e: Exception) { return reject(job, "divide_failed") }
        if (parts.isEmpty()) return reject(job, "empty_text")
        when (val v = limiter.reserve(job.to, parts.size, gateway.simCountryIso(job.simSubscriptionId))) {
            is LimitVerdict.Denied -> return limit(job, v.detail)
            LimitVerdict.Allowed -> {}
        }

        if (!ledger.start(job.jobId, parts.size, job.leaseExpires))       // marker, durable
            return if (ledger.exists(job.jobId)) SendOutcome.AlreadyStarted else SendOutcome.StorageFailed
        try {
            gateway.sendMultipart(job.jobId, job.simSubscriptionId, job.to, parts)
        } catch (e: SecurityException) {
            return failed(job, "permission_denied")
        } catch (e: Exception) {
            return failed(job, "send_exception")        // never retried: the job id stays marked
        }
        ledger.markDispatched(job.jobId)
        return SendOutcome.Dispatched(parts.size)
    }

    private fun reject(job: SignedJob, reason: String): SendOutcome {
        ledger.fail(job.jobId, reason, job.leaseExpires); Log.d(TAG, "job rejected: $reason"); return SendOutcome.Rejected(reason)
    }

    private fun limit(job: SignedJob, detail: String): SendOutcome {
        ledger.fail(job.jobId, "limit_exceeded", job.leaseExpires); Log.d(TAG, "job refused by phone limits: $detail"); return SendOutcome.LimitExceeded(detail)
    }

    private fun failed(job: SignedJob, reason: String): SendOutcome {
        ledger.fail(job.jobId, reason, job.leaseExpires); Log.d(TAG, "job failed: $reason"); return SendOutcome.Failed(reason)
    }

    companion object {
        val E164 = Regex("^\\+[1-9][0-9]{7,14}$")
        private const val TAG = "GwSms"
    }
}
