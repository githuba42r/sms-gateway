package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.contacts.ContactsRunOutcome
import dagger.hilt.android.EntryPointAccessors

/** One contacts snapshot upload: the periodic work, the expedited `contacts-sync` and the delayed 429 retry all run this. */
class ContactsSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (val r = ep.contacts().run(runAttemptCount, onlyIfChanged = inputData.getBoolean(KEY_IF_CHANGED, false))) {
            ContactsRunOutcome.Done -> Result.success()
            ContactsRunOutcome.Retry -> Result.retry()
            is ContactsRunOutcome.RetryAfter -> { WorkScheduler.enqueueContactsRetry(applicationContext, r.seconds); Result.success() }
        }
    }

    companion object { const val KEY_IF_CHANGED = "if_changed" }

    /** Needed for expedited work before Android 12 and when the expedited quota is gone. */
    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
}
