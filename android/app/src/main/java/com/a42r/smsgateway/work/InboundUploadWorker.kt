package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.sms.UploadOutcome
import dagger.hilt.android.EntryPointAccessors

/** Drains the inbound outbox (unique `upload-inbound`, and the delayed 429 follow-up). No attempt cap: messages must not be lost. */
class InboundUploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (val r = ep.inboundUploader().run()) {
            UploadOutcome.Done -> Result.success()
            UploadOutcome.Retry -> Result.retry()
            is UploadOutcome.RetryAfter -> { WorkScheduler.enqueueInboundUploadRetry(applicationContext, r.seconds); Result.success() }
        }
    }

    /** Needed for expedited work before Android 12 and when the expedited quota is gone. */
    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
}
