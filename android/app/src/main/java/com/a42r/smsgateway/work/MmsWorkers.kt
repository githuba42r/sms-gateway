package com.a42r.smsgateway.work

import android.content.Context
import android.net.ConnectivityManager
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import com.a42r.smsgateway.mms.MmsUploadOutcome
import com.a42r.smsgateway.sms.HistoryOutcome
import com.a42r.smsgateway.sms.HistoryRequest
import dagger.hilt.android.EntryPointAccessors

/** One scan of the provider for new MMS (unique `mms-scan*`). Schedules the upload, and a later re-scan while a notification waits for its download. */
class MmsScanWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        val r = try { ep.mmsScanner().scanLive() } catch (e: SecurityException) { null } ?: return Result.success()
        if (r.added > 0) WorkScheduler.enqueueMmsUpload(applicationContext)
        // The default app has not downloaded an MMS yet: look again later, with growing gaps (it gives up after a day by itself).
        if (r.waiting > 0) {
            val attempt = inputData.getInt(KEY_ATTEMPT, 0)
            WorkScheduler.enqueueMmsScanWaiting(applicationContext, attempt + 1, WAIT_GAPS_S[minOf(attempt, WAIT_GAPS_S.size - 1)])
        }
        return Result.success()
    }

    companion object { const val KEY_ATTEMPT = "attempt"; val WAIT_GAPS_S = listOf(300L, 600L, 1200L, 2400L, 3600L) }
}

/** Uploads the MMS outbox (unique `mms-upload`; `mms-upload-wifi` runs the attachments of older messages under the unmetered constraint). */
class MmsUploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        val cm = applicationContext.getSystemService(ConnectivityManager::class.java)
        val unmetered = inputData.getBoolean(KEY_UNMETERED, false) || (cm != null && runCatching { !cm.isActiveNetworkMetered }.getOrDefault(false))
        return when (val r = ep.mmsUploader().run(unmetered)) {
            MmsUploadOutcome.Done -> Result.success()
            MmsUploadOutcome.Retry -> Result.retry()
            is MmsUploadOutcome.RetryAfter -> { WorkScheduler.enqueueMmsUploadRetry(applicationContext, r.seconds); Result.success() }
            MmsUploadOutcome.WaitUnmetered -> { WorkScheduler.enqueueMmsUploadUnmetered(applicationContext); Result.success() }
        }
    }

    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
    companion object { const val KEY_UNMETERED = "unmetered" }
}

/** One MMS history scan (unique `mms-history`), resumable like the SMS one. */
class MmsHistoryWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val request = HistoryRequest.fromWire(inputData.getString(HistorySyncWorker.KEY_REQUEST)) ?: return Result.success()
        val ep = EntryPointAccessors.fromApplication(applicationContext, GatewayEntryPoint::class.java)
        val r = try {
            ep.mmsScanner().scanHistory(request, { isStopped }) { ep.mmsUploader().run(unmetered = false) }
        } catch (e: SecurityException) { HistoryOutcome.Done }
        WorkScheduler.enqueueMmsUpload(applicationContext)
        return when (r) {
            HistoryOutcome.Done -> Result.success()
            HistoryOutcome.Retry -> if (runAttemptCount < MAX_ATTEMPTS) Result.retry() else { ep.mmsScanner().cancelHistory(); Result.success() }
            HistoryOutcome.Stopped -> Result.retry()
            is HistoryOutcome.RetryAfter -> { WorkScheduler.enqueueMmsHistory(applicationContext, request, replace = true, delayS = r.seconds); Result.success() }
        }
    }

    override suspend fun getForegroundInfo(): ForegroundInfo = foregroundInfo(applicationContext)
    private companion object { const val MAX_ATTEMPTS = 8 }
}
