package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.sms.FlushResult
import dagger.hilt.android.EntryPointAccessors

/** Delivers pending aggregate states (sent/delivered/failed) to the server; retries with the same state. */
class ReportWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (ep.reporter().flush()) {
            FlushResult.Done -> Result.success()
            FlushResult.Retry -> if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else Result.success()
        }
    }

    private companion object { const val MAX_ATTEMPTS = 12 }
}
