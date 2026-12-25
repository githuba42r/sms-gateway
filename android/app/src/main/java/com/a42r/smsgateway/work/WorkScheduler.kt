package com.a42r.smsgateway.work

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import com.a42r.smsgateway.contacts.ContactsWorkSpec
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

    /** Report flush, unique work `report`; see [ReportPolicy]. */
    fun scheduleReport(context: Context) {
        val wm = WorkManager.getInstance(context)
        var failed = false
        val states = try { wm.getWorkInfosForUniqueWork(REPORT).get(2, TimeUnit.SECONDS).map { it.state } } catch (e: Exception) { failed = true; emptyList() }
        val req = OneTimeWorkRequestBuilder<ReportWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        wm.enqueueUniqueWork(REPORT, ReportPolicy.choose(states, failed), req)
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

    // ---- contacts sync (Task 42) ----

    /** Daily, flex 2 h, needs network and a not-low battery. KEEP: repeated app starts never reset its timing. */
    fun scheduleContactsPeriodic(context: Context) {
        val req = PeriodicWorkRequestBuilder<ContactsSyncWorker>(ContactsWorkSpec.PERIOD_HOURS, TimeUnit.HOURS, ContactsWorkSpec.FLEX_HOURS, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).setRequiresBatteryNotLow(true).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 5, TimeUnit.MINUTES).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(ContactsWorkSpec.PERIODIC_NAME, ContactsWorkSpec.PERIODIC_POLICY, req)
    }

    /** Expedited unique `contacts-sync`; KEEP dedupes against a queued or running sync (doorbell, observer, button, grant). */
    fun enqueueContactsNow(context: Context) {
        val req = OneTimeWorkRequestBuilder<ContactsSyncWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(ContactsWorkSpec.NOW_NAME, ContactsWorkSpec.NOW_POLICY, req)
    }

    /** The ContentObserver's run (unique `contacts-sync-observer`, KEEP, not expedited): uploads only if the address book changed. */
    fun enqueueContactsIfChanged(context: Context) {
        val req = OneTimeWorkRequestBuilder<ContactsSyncWorker>().setConstraints(connected)
            .setInputData(androidx.work.workDataOf(ContactsSyncWorker.KEY_IF_CHANGED to true))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(ContactsWorkSpec.OBSERVER_NAME, ExistingWorkPolicy.KEEP, req)
    }

    /** After a 429: a delayed (not expedited) run once the server's Retry-After has passed. */
    fun enqueueContactsRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<ContactsSyncWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected).build()
        WorkManager.getInstance(context).enqueueUniqueWork(ContactsWorkSpec.RETRY_NAME, ExistingWorkPolicy.REPLACE, req)
    }

    fun cancelContactsPeriodic(context: Context) { WorkManager.getInstance(context).cancelUniqueWork(ContactsWorkSpec.PERIODIC_NAME) }

    fun cancelContactsOneTime(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(ContactsWorkSpec.NOW_NAME); wm.cancelUniqueWork(ContactsWorkSpec.RETRY_NAME); wm.cancelUniqueWork(ContactsWorkSpec.OBSERVER_NAME)
    }

    // ---- contact edits from the web (Task 59) ----

    /**
     * Unique `contacts-apply`, expedited when the quota allows, network required, backoff. Same policy as the report flush
     * ([ReportPolicy]): a request during a run appends exactly one follow-up, so an edit that arrives after the run's last fetch is never lost.
     */
    fun enqueueContactsApply(context: Context) {
        val wm = WorkManager.getInstance(context)
        var failed = false
        val states = try { wm.getWorkInfosForUniqueWork(WorkNames.CONTACTS_APPLY).get(2, TimeUnit.SECONDS).map { it.state } } catch (e: Exception) { failed = true; emptyList() }
        val req = OneTimeWorkRequestBuilder<ContactsApplyWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        wm.enqueueUniqueWork(WorkNames.CONTACTS_APPLY, ReportPolicy.choose(states, failed), req)
    }

    /** After a 429: a delayed (not expedited) run once the server's Retry-After has passed. */
    fun enqueueContactsApplyRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<ContactsApplyWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(WorkNames.CONTACTS_APPLY_RETRY, ExistingWorkPolicy.REPLACE, req)
    }

    // ---- inbound SMS (Task 17) ----

    /**
     * Unique `upload-inbound` after a message was stored (or on a doorbell / app start). Same policy as the report flush: a
     * request while a run is active appends exactly one follow-up, so a message stored just after the run's last outbox read is
     * never stranded. Expedited when quota allows (a text should reach the server within seconds), network-constrained, backoff.
     */
    fun enqueueInboundUpload(context: Context) {
        val wm = WorkManager.getInstance(context)
        var failed = false
        val states = try { wm.getWorkInfosForUniqueWork(WorkNames.UPLOAD_INBOUND).get(2, TimeUnit.SECONDS).map { it.state } } catch (e: Exception) { failed = true; emptyList() }
        val req = OneTimeWorkRequestBuilder<InboundUploadWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        wm.enqueueUniqueWork(WorkNames.UPLOAD_INBOUND, ReportPolicy.choose(states, failed), req)
    }

    /** After a 429: a delayed one-time run once the server's Retry-After has passed. */
    fun enqueueInboundUploadRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<InboundUploadWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(WorkNames.UPLOAD_INBOUND_RETRY, ExistingWorkPolicy.REPLACE, req)
    }

    /** Unique `history-sync` (not expedited: it can be long). [replace]: a new user request; otherwise KEEP. */
    fun enqueueHistorySync(context: Context, request: com.a42r.smsgateway.sms.HistoryRequest, replace: Boolean, delayS: Long = 0) {
        val req = OneTimeWorkRequestBuilder<HistorySyncWorker>()
            .setInputData(androidx.work.workDataOf(HistorySyncWorker.KEY_REQUEST to request.wire)).setConstraints(connected)
            .setInitialDelay(delayS, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES).build()
        WorkManager.getInstance(context).enqueueUniqueWork(if (delayS > 0) WorkNames.HISTORY_SYNC_RETRY else WorkNames.HISTORY_SYNC,
            if (replace || delayS > 0) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP, req)
    }

    fun cancelHistorySync(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(WorkNames.HISTORY_SYNC); wm.cancelUniqueWork(WorkNames.HISTORY_SYNC_RETRY)
    }

    /** Unpair / device removed / re-pair: no queued work may talk to the old server. Every unique name the app uses. */
    fun cancelAll(context: Context) {
        val wm = WorkManager.getInstance(context)
        WorkNames.all.forEach { wm.cancelUniqueWork(it) }
    }
}

/** Every unique work name, so [WorkScheduler.cancelAll] cannot forget one (pinned by a test). */
object WorkNames {
    const val UPLOAD_INBOUND = "upload-inbound"
    const val UPLOAD_INBOUND_RETRY = "upload-inbound-retry"
    const val HISTORY_SYNC = "history-sync"
    const val HISTORY_SYNC_RETRY = "history-sync-retry"
    const val CONTACTS_APPLY = "contacts-apply"
    const val CONTACTS_APPLY_RETRY = "contacts-apply-retry"
    val all: List<String> = listOf(
        WorkScheduler.SEND, WorkScheduler.REPORT, WorkScheduler.TOKEN_SYNC,
        WorkScheduler.HEARTBEAT, WorkScheduler.HEARTBEAT_NOW, WorkScheduler.HEARTBEAT_RETRY,
        ContactsWorkSpec.PERIODIC_NAME, ContactsWorkSpec.NOW_NAME, ContactsWorkSpec.RETRY_NAME, ContactsWorkSpec.OBSERVER_NAME,
        UPLOAD_INBOUND, UPLOAD_INBOUND_RETRY, HISTORY_SYNC, HISTORY_SYNC_RETRY, CONTACTS_APPLY, CONTACTS_APPLY_RETRY,
    )
}

/**
 * Policy for the unique `report` flush. Idle / queued / backing off: REPLACE, so a fresh result is not delayed by an old backoff.
 * RUNNING: the running flush may already have passed its last ledger check, so exactly ONE follow-up is appended (a request is never
 * missed); if a follow-up is already queued, KEEP (no chain growth). If the lookup failed: append (never replaces a running flush,
 * never drops the request).
 */
object ReportPolicy {
    fun choose(states: List<WorkInfo.State>, lookupFailed: Boolean): ExistingWorkPolicy = when {
        lookupFailed -> ExistingWorkPolicy.APPEND_OR_REPLACE
        WorkInfo.State.RUNNING in states ->
            if (WorkInfo.State.BLOCKED in states || WorkInfo.State.ENQUEUED in states) ExistingWorkPolicy.KEEP else ExistingWorkPolicy.APPEND_OR_REPLACE
        else -> ExistingWorkPolicy.REPLACE
    }
}
