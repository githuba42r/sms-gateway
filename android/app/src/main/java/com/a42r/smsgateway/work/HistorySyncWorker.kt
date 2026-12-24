package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.a42r.smsgateway.sms.HistoryOutcome
import com.a42r.smsgateway.sms.HistoryRequest
import dagger.hilt.android.EntryPointAccessors

/**
 * One history upload (unique `history-sync`). Progress is persisted by [com.a42r.smsgateway.sms.HistorySync] after every page, so
 * a stop (cancel, constraints lost, the 10-minute execution limit) and the retry that follows resume where they were.
 */
class HistorySyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val request = HistoryRequest.fromWire(inputData.getString(KEY_REQUEST)) ?: return Result.success()
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (val r = ep.historySync().run(request) { isStopped }) {
            HistoryOutcome.Done -> Result.success()
            HistoryOutcome.Retry -> if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else { ep.historySync().abandon("gave_up"); Result.success() }
            HistoryOutcome.Stopped -> Result.retry()        // ignored by WorkManager after a cancel; a system stop resumes
            is HistoryOutcome.RetryAfter -> { WorkScheduler.enqueueHistorySync(applicationContext, request, replace = true, delayS = r.seconds); Result.success() }
        }
    }

    companion object {
        const val KEY_REQUEST = "request"
        private const val MAX_ATTEMPTS = 8
    }
}
