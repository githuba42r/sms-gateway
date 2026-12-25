package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.contacts.ApplyOutcome
import dagger.hilt.android.EntryPointAccessors

/** Applies the contact edits made in the web app (Task 59): the doorbell, the heartbeat answer and the app start queue it. */
class ContactsApplyWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (val r = ep.contactsApply().run(runAttemptCount)) {
            ApplyOutcome.Done -> Result.success()
            ApplyOutcome.Retry -> Result.retry()
            is ApplyOutcome.RetryAfter -> { WorkScheduler.enqueueContactsApplyRetry(applicationContext, r.seconds); Result.success() }
            ApplyOutcome.More -> { WorkScheduler.enqueueContactsApply(applicationContext); Result.success() }
        }
    }

    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
}
