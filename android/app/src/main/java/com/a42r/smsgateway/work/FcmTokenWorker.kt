package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.a42r.smsgateway.fcm.TokenSyncResult
import dagger.hilt.android.EntryPointAccessors

/** Unique work `fcm-token-sync`: compares the live FCM token with the registered one and PUTs it when different; backoff on failure. */
class FcmTokenWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        return when (ep.tokenSync().sync()) {
            TokenSyncResult.RetryLater -> if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else Result.success()
            else -> Result.success()          // Insecure / Rejected / PairingInvalid are final: no pointless retries
        }
    }
    private companion object { const val MAX_ATTEMPTS = 8 }
}
