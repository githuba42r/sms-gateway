package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import com.a42r.smsgateway.heartbeat.HeartbeatNowPolicy
import com.a42r.smsgateway.heartbeat.HeartbeatSettings
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkInfo
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

object WorkScheduler {
    const val SEND = "send"
    const val REPORT = "report"

    /** Expedited unique `send` run; falls back to a normal job if the expedited quota is spent. APPEND so a doorbell during a run is never lost. */
    fun enqueueSend(context: Context) {
        val req = OneTimeWorkRequestBuilder<SendWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(SEND, ExistingWorkPolicy.APPEND_OR_REPLACE, req)
    }

    const val TOKEN_SYNC = "fcm-token-sync"

    /** Unique `fcm-token-sync`; KEEP so repeated app starts / onNewToken calls do not stack or reset a backoff in progress. */
    fun enqueueTokenSync(context: Context) {
        val req = OneTimeWorkRequestBuilder<FcmTokenWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(TOKEN_SYNC, ExistingWorkPolicy.KEEP, req)
    }

    /**
     * Report flush. Keyed unique work, no append chain: while a flush is RUNNING it is kept (its loop re-checks the ledger before it
     * ends); otherwise an idle or backing-off one is replaced so a fresh result is not delayed by an old backoff.
     */
    fun scheduleReport(context: Context) {
        val wm = WorkManager.getInstance(context)
        val running = try { wm.getWorkInfosForUniqueWork(REPORT).get(2, TimeUnit.SECONDS).any { it.state == WorkInfo.State.RUNNING } } catch (e: Exception) { true }
        val req = OneTimeWorkRequestBuilder<ReportWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        wm.enqueueUniqueWork(REPORT, if (running) ExistingWorkPolicy.KEEP else ExistingWorkPolicy.REPLACE, req)
    }

    const val HEARTBEAT = "heartbeat"
    const val HEARTBEAT_NOW = "heartbeat-now"
    const val HEARTBEAT_RETRY = "heartbeat-retry"
    private val connected = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /**
     * Periodic unique work `heartbeat`. UPDATE keeps the next-run time while changing the period. WorkManager's minimum is 15 minutes
     * (the setting is clamped to that), and no exact alarms are used: the OS may defer a run in Doze, the server tolerates 2x the interval.
     */
    fun schedulePeriodicHeartbeat(context: Context, intervalS: Int) {
        val req = PeriodicWorkRequestBuilder<HeartbeatWorker>(HeartbeatSettings.clamp(intervalS).toLong(), TimeUnit.SECONDS)
            .setConstraints(connected).setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(HEARTBEAT, ExistingPeriodicWorkPolicy.UPDATE, req)
    }

    /** One-time expedited unique `heartbeat-now` (doorbell ping, app start, after pairing, the button). See [HeartbeatNowPolicy]. */
    fun enqueueHeartbeatNow(context: Context) {
        val wm = WorkManager.getInstance(context)
        val states = try { wm.getWorkInfosForUniqueWork(HEARTBEAT_NOW).get(2, TimeUnit.SECONDS).map { it.state } } catch (e: Exception) { emptyList() }
        val req = OneTimeWorkRequestBuilder<HeartbeatWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        wm.enqueueUniqueWork(HEARTBEAT_NOW, HeartbeatNowPolicy.choose(states), req)
    }

    /** After a 429: a delayed (so not expedited) one-time run; the server's Retry-After, never a hot loop. */
    fun enqueueHeartbeatRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<HeartbeatWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected).build()
        WorkManager.getInstance(context).enqueueUniqueWork(HEARTBEAT_RETRY, ExistingWorkPolicy.REPLACE, req)
    }

    /** Unpair: no queued work may talk to the old server. */
    fun cancelAll(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(SEND); wm.cancelUniqueWork(REPORT); wm.cancelUniqueWork(TOKEN_SYNC)
        wm.cancelUniqueWork(HEARTBEAT); wm.cancelUniqueWork(HEARTBEAT_NOW); wm.cancelUniqueWork(HEARTBEAT_RETRY)
    }
}
