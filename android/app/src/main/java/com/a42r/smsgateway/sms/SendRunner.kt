package com.a42r.smsgateway.sms

import android.os.SystemClock
import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.ManifestSignatureException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.SignedJob
import kotlinx.coroutines.CancellationException

enum class RunResult { Done, MoreWork, Retry }

/** The body of SendWorker, free of WorkManager so it can be tested with fakes. */
class SendRunner(
    private val api: GatewayApi,
    private val sender: SmsSender,
    private val ledger: JobLedger,
    private val reporter: JobReporter,
    private val state: GatewayState,
    private val maxJobs: Int = MAX_JOBS,
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
    private val elapsedMs: () -> Long = { SystemClock.elapsedRealtime() },
    /** MMS jobs (`kind` mms) go here; without it they are refused (`mms_unsupported`). */
    private val mms: com.a42r.smsgateway.mms.MmsSendRunner? = null,
) {
    suspend fun run(): RunResult {
        recoverInterrupted()
        safeFlush()
        var pulled = 0
        while (pulled < maxJobs) {
            val job: SignedJob?
            try { job = api.pullJob() }
            catch (e: PairingInvalidException) { return RunResult.Done }
            catch (e: NotPairedException) { return RunResult.Done }
            catch (e: InsecureServerException) { return RunResult.Done }
            catch (e: ManifestSignatureException) { return RunResult.Done }     // discarded: nothing sent, nothing reported
            catch (e: GatewayIoException) { Log.d(TAG, "pull failed: ${e.message}"); return RunResult.Retry }
            if (job == null) return RunResult.Done
            pulled++
            if (LeaseClock.remainingS(job, now(), elapsedMs()) < MIN_LEASE_S) {
                // Definitely unsent: tell the server so it does not wait for the lease to lapse into `unknown`.
                state.count("lease_too_short")
                if (!ledger.exists(job.jobId)) { ledger.fail(job.jobId, "lease_too_short", job.leaseExpires); state.setLastJob("failed"); safeFlush() }
                continue
            }
            val sent = when {
                job.kind != "mms" -> sender.send(job)
                mms == null -> { ledger.fail(job.jobId, "mms_unsupported", job.leaseExpires); SendOutcome.Rejected("mms_unsupported") }
                else -> mms.send(job)
            }
            when (val out = sent) {
                is SendOutcome.Dispatched -> state.setLastJob("sending")
                SendOutcome.AlreadyStarted -> state.count("job_duplicate_pull")
                is SendOutcome.Rejected -> state.setLastJob("failed")
                is SendOutcome.Failed -> state.setLastJob("failed")
                is SendOutcome.LimitExceeded -> { state.count("limit_exceeded"); state.setLimitHit(out.detail); state.setLastJob("failed") }
                SendOutcome.StorageFailed -> {
                    // No durable marker, so nothing was sent. The ledger is unusable: report directly, best effort.
                    state.count("storage_failed"); state.setLastJob("failed")
                    try { api.report(job.jobId, "failed", null, "storage_failed") } catch (e: CancellationException) { throw e } catch (e: Exception) { }
                }
            }
            safeFlush()
            // One MMS hand-off per run: the run waits (up to 2 min) for its callback, and an expedited job's window is short, so a
            // further MMS goes to a fresh run instead of being stopped mid-way.
            if (job.kind == "mms" && sent is SendOutcome.Dispatched) return RunResult.MoreWork
        }
        return RunResult.MoreWork
    }

    /** A report failure of any kind must never kill the run (pending states stay in the ledger for the report worker). */
    private suspend fun safeFlush() {
        try { reporter.flush() } catch (e: CancellationException) { throw e }
        catch (e: Exception) { Log.w(TAG, "report flush failed: ${e.javaClass.simpleName}"); state.count("report_error") }
    }

    /**
     * STARTED markers written by a DEAD process run: the SMS may or may not have left, so it is never re-sent and nothing is
     * reported. The server's expire sweep turns the lapsed lease into `unknown` within lease_s (spec 14a: "may or may not have been sent").
     * Markers of the current run belong to a live worker and are left alone.
     */
    private fun recoverInterrupted() {
        for (rec in ledger.interrupted()) { ledger.abandon(rec.jobId); state.count("interrupted_abandoned") }
        mms?.recover()
    }

    companion object { const val MAX_JOBS = 5; const val MIN_LEASE_S = 10; private const val TAG = "GwSend" }
}
