package com.a42r.smsgateway.work

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.R
import com.a42r.smsgateway.sms.RunResult
import dagger.hilt.android.EntryPointAccessors

/** Pulls and sends up to 5 jobs per run (unique work `send`). */
class SendWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        // Firebase gives no onNewToken for the named app: re-check the token on every worker run (bounded, best effort).
        try { kotlinx.coroutines.withTimeoutOrNull(8_000) { ep.tokenSync().sync() } } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Exception) {}
        val r = ep.runner().run()
        if (ep.ledger().pendingReports().isNotEmpty()) WorkScheduler.scheduleReport(applicationContext)
        return when (r) {
            RunResult.Done -> Result.success()
            RunResult.MoreWork -> { WorkScheduler.enqueueSend(applicationContext); Result.success() }
            RunResult.Retry -> if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else Result.success()
        }
    }

    /** Needed for expedited work before Android 12 and when the expedited quota is gone (foreground-service fallback). */
    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)

    private companion object { const val MAX_ATTEMPTS = 5 }
}

internal const val CHANNEL = "gateway_work"
internal const val NOTIFICATION_ID = 4201

/** Minimal, non-sensitive notification: no recipient, no text. Type dataSync (declared in the manifest) on API 29+. */
internal fun foregroundInfo(context: Context): ForegroundInfo {
    val nm = context.getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= 26) {
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Gateway activity", NotificationManager.IMPORTANCE_LOW))
    }
    val n = NotificationCompat.Builder(context, CHANNEL)
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle("SMS Gateway")
        .setContentText("Working")
        .setOngoing(true).setSilent(true).setOnlyAlertOnce(true)
        .setVisibility(NotificationCompat.VISIBILITY_SECRET)
        .build()
    return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
    else ForegroundInfo(NOTIFICATION_ID, n)
}
