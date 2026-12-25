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
import java.util.concurrent.Executor
import java.util.concurrent.Executors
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
    fun scheduleReport(context: Context) = OffMain.run {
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
    fun enqueueHeartbeatNow(context: Context) = OffMain.run {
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

    /** The throttle's trailing run (unique `contacts-sync-trailing`, KEEP, delayed): uploads only if the address book changed. */
    fun enqueueContactsTrailing(context: Context, delayMs: Long) {
        val req = OneTimeWorkRequestBuilder<ContactsSyncWorker>().setInitialDelay(delayMs, TimeUnit.MILLISECONDS).setConstraints(connected)
            .setInputData(androidx.work.workDataOf(ContactsSyncWorker.KEY_IF_CHANGED to true))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(ContactsWorkSpec.TRAILING_NAME, ExistingWorkPolicy.KEEP, req)
    }

    /**
     * Content-URI trigger (unique `contacts-sync-trigger`): fires after a change to the contacts provider even when the app process is
     * gone, needs network (a change made offline runs when it returns), and is one-shot per fire, so [ContactsTriggerWorker] re-arms it.
     * [fromWorker] appends behind the running instance (APPEND_OR_REPLACE); an app start uses KEEP so a pending trigger is never reset.
     * The OS batches these (no foreground service, no wake lock of ours).
     */
    fun armContactsTrigger(context: Context, fromWorker: Boolean) {
        val c = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED)
            .addContentUriTrigger(android.provider.ContactsContract.Contacts.CONTENT_URI, true)
            .addContentUriTrigger(android.provider.ContactsContract.RawContacts.CONTENT_URI, true)
            .addContentUriTrigger(android.provider.ContactsContract.Data.CONTENT_URI, true)
            .setTriggerContentUpdateDelay(ContactsWorkSpec.TRIGGER_UPDATE_DELAY_S, TimeUnit.SECONDS)
            .setTriggerContentMaxDelay(ContactsWorkSpec.TRIGGER_MAX_DELAY_S, TimeUnit.SECONDS).build()
        val req = OneTimeWorkRequestBuilder<ContactsTriggerWorker>().setConstraints(c).build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            ContactsWorkSpec.TRIGGER_NAME, if (fromWorker) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP, req)
    }

    fun cancelContactsTrigger(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(ContactsWorkSpec.TRIGGER_NAME); wm.cancelUniqueWork(ContactsWorkSpec.TRAILING_NAME)
    }

    /** After a 429: a delayed (not expedited) run once the server's Retry-After has passed. */
    fun enqueueContactsRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<ContactsSyncWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected).build()
        WorkManager.getInstance(context).enqueueUniqueWork(ContactsWorkSpec.RETRY_NAME, ExistingWorkPolicy.REPLACE, req)
    }

    fun cancelContactsPeriodic(context: Context) { WorkManager.getInstance(context).cancelUniqueWork(ContactsWorkSpec.PERIODIC_NAME) }

    fun cancelContactsOneTime(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(ContactsWorkSpec.NOW_NAME); wm.cancelUniqueWork(ContactsWorkSpec.RETRY_NAME); wm.cancelUniqueWork(ContactsWorkSpec.OBSERVER_NAME); wm.cancelUniqueWork(ContactsWorkSpec.TRAILING_NAME)
    }

    // ---- contact edits from the web (Task 59) ----

    /**
     * Unique `contacts-apply`, expedited when the quota allows, network required, backoff. Same policy as the report flush
     * ([ReportPolicy]): a request during a run appends exactly one follow-up, so an edit that arrives after the run's last fetch is never lost.
     */
    fun enqueueContactsApply(context: Context) = OffMain.run {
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
    fun enqueueInboundUpload(context: Context) = OffMain.run {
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

    // ---- MMS (docs/superpowers/specs/2026-12-25-mms-design.md) ----

    private fun mmsScan(name: String, policy: ExistingWorkPolicy, delayS: Long, context: Context, attempt: Int = 0) {
        // No network constraint: a scan only reads the phone's own storage and queues the message, so it is never lost while offline.
        val req = OneTimeWorkRequestBuilder<MmsScanWorker>().setInitialDelay(delayS, TimeUnit.SECONDS)
            .setInputData(androidx.work.workDataOf(MmsScanWorker.KEY_ATTEMPT to attempt))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(name, policy, req)
    }

    /** Unique `mms-scan` now; KEEP dedupes against one that is queued or running (a run in progress reads the provider afresh anyway). */
    fun enqueueMmsScan(context: Context) = mmsScan(WorkNames.MMS_SCAN, ExistingWorkPolicy.KEEP, 0, context)

    /** The ContentObserver's debounced run: REPLACE restarts the short delay with every change. */
    fun enqueueMmsScanDebounced(context: Context, delayS: Long) = mmsScan(WorkNames.MMS_SCAN_OBSERVER, ExistingWorkPolicy.REPLACE, delayS, context)

    /** After a WAP push: one scan after each delay, replacing the ladder of an earlier push. */
    fun enqueueMmsScanLadder(context: Context, delaysS: List<Long>) =
        delaysS.forEachIndexed { i, d -> mmsScan(WorkNames.mmsLadder(i), ExistingWorkPolicy.REPLACE, d, context) }

    /** An MMS notification is still waiting for the default app's download: look again after [delayS]. */
    fun enqueueMmsScanWaiting(context: Context, attempt: Int, delayS: Long) = mmsScan(WorkNames.MMS_SCAN_WAITING, ExistingWorkPolicy.REPLACE, delayS, context, attempt)

    /** Unique `mms-upload`, the same append-one-follow-up policy as the SMS upload; expedited when quota allows. */
    fun enqueueMmsUpload(context: Context) = OffMain.run {
        val wm = WorkManager.getInstance(context)
        var failed = false
        val states = try { wm.getWorkInfosForUniqueWork(WorkNames.MMS_UPLOAD).get(2, TimeUnit.SECONDS).map { it.state } } catch (e: Exception) { failed = true; emptyList() }
        val req = OneTimeWorkRequestBuilder<MmsUploadWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        wm.enqueueUniqueWork(WorkNames.MMS_UPLOAD, ReportPolicy.choose(states, failed), req)
    }

    /** After a 429: a delayed run once the server's Retry-After has passed. */
    fun enqueueMmsUploadRetry(context: Context, afterS: Long) {
        val req = OneTimeWorkRequestBuilder<MmsUploadWorker>().setInitialDelay(afterS, TimeUnit.SECONDS).setConstraints(connected)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build()
        WorkManager.getInstance(context).enqueueUniqueWork(WorkNames.MMS_UPLOAD_RETRY, ExistingWorkPolicy.REPLACE, req)
    }

    /** The attachments of older messages: runs under the UNMETERED constraint (Wi-Fi), KEEP so it is queued at most once. */
    fun enqueueMmsUploadUnmetered(context: Context) {
        val req = OneTimeWorkRequestBuilder<MmsUploadWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.UNMETERED).build())
            .setInputData(androidx.work.workDataOf(MmsUploadWorker.KEY_UNMETERED to true))
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES).build()
        WorkManager.getInstance(context).enqueueUniqueWork(WorkNames.MMS_UPLOAD_WIFI, ExistingWorkPolicy.KEEP, req)
    }

    /** Unique `mms-history` (not expedited: it can be long). [replace]: a new user request; otherwise KEEP. */
    fun enqueueMmsHistory(context: Context, request: com.a42r.smsgateway.sms.HistoryRequest, replace: Boolean, delayS: Long = 0) {
        val req = OneTimeWorkRequestBuilder<MmsHistoryWorker>()
            .setInputData(androidx.work.workDataOf(HistorySyncWorker.KEY_REQUEST to request.wire)).setConstraints(connected)
            .setInitialDelay(delayS, TimeUnit.SECONDS).setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES).build()
        WorkManager.getInstance(context).enqueueUniqueWork(if (delayS > 0) WorkNames.MMS_HISTORY_RETRY else WorkNames.MMS_HISTORY,
            if (replace || delayS > 0) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP, req)
    }

    fun cancelMmsHistory(context: Context) {
        val wm = WorkManager.getInstance(context)
        wm.cancelUniqueWork(WorkNames.MMS_HISTORY); wm.cancelUniqueWork(WorkNames.MMS_HISTORY_RETRY)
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
    const val MMS_SCAN = "mms-scan"
    const val MMS_SCAN_OBSERVER = "mms-scan-observer"
    const val MMS_SCAN_WAITING = "mms-scan-waiting"
    const val MMS_UPLOAD = "mms-upload"
    const val MMS_UPLOAD_RETRY = "mms-upload-retry"
    const val MMS_UPLOAD_WIFI = "mms-upload-wifi"
    const val MMS_HISTORY = "mms-history"
    const val MMS_HISTORY_RETRY = "mms-history-retry"
    const val MMS_LADDER_RUNGS = 5
    fun mmsLadder(i: Int) = "mms-scan-r$i"
    val all: List<String> = listOf(
        WorkScheduler.SEND, WorkScheduler.REPORT, WorkScheduler.TOKEN_SYNC,
        WorkScheduler.HEARTBEAT, WorkScheduler.HEARTBEAT_NOW, WorkScheduler.HEARTBEAT_RETRY,
        ContactsWorkSpec.PERIODIC_NAME, ContactsWorkSpec.NOW_NAME, ContactsWorkSpec.RETRY_NAME, ContactsWorkSpec.OBSERVER_NAME,
        ContactsWorkSpec.TRIGGER_NAME, ContactsWorkSpec.TRAILING_NAME,
        UPLOAD_INBOUND, UPLOAD_INBOUND_RETRY, HISTORY_SYNC, HISTORY_SYNC_RETRY, CONTACTS_APPLY, CONTACTS_APPLY_RETRY,
        MMS_SCAN, MMS_SCAN_OBSERVER, MMS_SCAN_WAITING, MMS_UPLOAD, MMS_UPLOAD_RETRY, MMS_UPLOAD_WIFI, MMS_HISTORY, MMS_HISTORY_RETRY,
    ) + (0 until MMS_LADDER_RUNGS).map { mmsLadder(it) }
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

/**
 * The enqueue functions that first look up the unique work's state block on a WorkManager future (up to 2 s). Called on the main
 * thread (the Send-heartbeat-now button, the MMS switch, after pairing) the whole call is handed to ONE background thread, in call
 * order; called from a worker, receiver executor or IO coroutine it runs inline, exactly as before (callers there rely on the
 * enqueue having happened when the call returns).
 */
object OffMain {
    private val executor: Executor = Executors.newSingleThreadExecutor { r -> Thread(r, "gw-enqueue").apply { isDaemon = true } }

    fun run(block: () -> Unit) = run(isMainThread(), executor, block)

    internal fun run(onMain: Boolean, background: Executor, block: () -> Unit) {
        if (!onMain) { block(); return }
        background.execute { try { block() } catch (e: Exception) { android.util.Log.w("GwWork", "enqueue failed: ${e.javaClass.simpleName}") } }
    }

    private fun isMainThread(): Boolean = try { android.os.Looper.myLooper() == android.os.Looper.getMainLooper() } catch (e: RuntimeException) { false }
}
