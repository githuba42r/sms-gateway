package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import dagger.hilt.android.EntryPointAccessors

/**
 * Runs when the contacts provider changed (WorkManager content-URI trigger, works with the app process gone). It only asks the
 * coordinator to queue the if-changed upload (throttled) and re-arms the trigger; the upload itself is [ContactsSyncWorker]'s.
 */
class ContactsTriggerWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java).contactsCoordinator().onContentTrigger()
        return Result.success()
    }
}
