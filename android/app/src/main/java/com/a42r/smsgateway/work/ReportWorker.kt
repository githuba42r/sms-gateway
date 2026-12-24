package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.a42r.smsgateway.sms.FlushResult
import dagger.hilt.android.EntryPointAccessors

/** Delivers pending aggregate states (sent/delivered/failed) to the server; retries with the same state. */
class ReportWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        // New results can arrive while this runs (the schedule policy keeps a RUNNING worker): re-check before finishing.
        repeat(MAX_PASSES) {
            when (ep.reporter().flush()) {
                FlushResult.Retry -> return if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else Result.success()
                FlushResult.Done -> if (ep.ledger().pendingReports().isEmpty() || ep.state().pairingInvalid) return Result.success()
            }
        }
        return Result.success()
    }

    private companion object { const val MAX_ATTEMPTS = 12; const val MAX_PASSES = 3 }
}
