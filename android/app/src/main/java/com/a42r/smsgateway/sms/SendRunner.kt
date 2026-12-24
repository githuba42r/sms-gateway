package com.a42r.smsgateway.sms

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
) {
    suspend fun run(): RunResult {
        recoverInterrupted()
        reporter.flush()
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
            if (job.leaseExpires - now() < MIN_LEASE_S) { state.count("lease_too_short"); continue }
            when (val out = sender.send(job)) {
                is SendOutcome.Dispatched -> state.setLastJob("sending")
                SendOutcome.AlreadyStarted -> state.count("job_duplicate_pull")
                is SendOutcome.Rejected -> state.setLastJob("failed")
                is SendOutcome.Failed -> state.setLastJob("failed")
            }
            reporter.flush()
        }
        return RunResult.MoreWork
    }

    /** A STARTED marker after a restart: unknown whether SMS left. Never re-send. Failed:interrupted while the lease lives. */
    private fun recoverInterrupted() {
        for (rec in ledger.interrupted()) {
            if (rec.leaseExpires - now() > 0) ledger.fail(rec.jobId, "interrupted", rec.leaseExpires) else ledger.abandon(rec.jobId)
        }
    }

    companion object { const val MAX_JOBS = 5; const val MIN_LEASE_S = 10; private const val TAG = "GwSend" }
}
