package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.heartbeat.RunOutcome
import dagger.hilt.android.EntryPointAccessors

/** Runs one heartbeat: the periodic unique work `heartbeat`, the expedited one-time `heartbeat-now` and the delayed `heartbeat-retry` all use it. */
class HeartbeatWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (val r = ep.heartbeat().run(runAttemptCount)) {
            RunOutcome.Done -> Result.success()
            RunOutcome.Retry -> Result.retry()
            is RunOutcome.RetryAfter -> { WorkScheduler.enqueueHeartbeatRetry(applicationContext, r.seconds); Result.success() }
        }
    }

    /** Needed for expedited work before Android 12 and when the expedited quota is gone. */
    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
}
