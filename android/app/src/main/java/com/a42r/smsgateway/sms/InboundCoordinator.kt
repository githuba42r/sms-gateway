package com.a42r.smsgateway.sms

/** The WorkManager side of inbound (bound to [com.a42r.smsgateway.work.WorkScheduler] in AppModule; faked in tests). */
interface InboundWork {
    /** Unique `upload-inbound`, network-constrained, expedited when quota allows, exponential backoff. */
    fun enqueueUpload()
    /** Unique `history-sync`. [replace] = a new user request replaces a running one; otherwise KEEP (doorbell repeats). */
    fun enqueueHistory(request: HistoryRequest, replace: Boolean)
    fun cancelHistory()
}

/**
 * Decides WHEN inbound work runs. History is never uploaded automatically (not on pairing, not on app start): only on the `sync`
 * doorbell (the web Resync button) and on the settings page's "Upload existing messages". The outbox is flushed on every trigger.
 */
class InboundCoordinator(
    private val work: InboundWork,
    private val isPaired: () -> Boolean,
    private val canReadSms: () -> Boolean,
    private val status: InboundStatusStore,
    /** MMS ride the same triggers (the web Resync, "Upload existing messages", its cancel); see [com.a42r.smsgateway.mms.MmsCoordinator]. */
    private val onSync: () -> Unit = {},
    private val onUploadExisting: (Int) -> Unit = {},
    private val onCancelHistory: () -> Unit = {},
) {
    private fun paired() = runCatching { isPaired() }.getOrDefault(false)

    /** Every process start: anything left in the outbox (WorkManager also keeps its own queue across reboots). */
    fun onAppStart() { if (paired()) work.enqueueUpload() }

    /** The `sync` doorbell. Without READ_SMS only the outbox is flushed and the reason is shown on the Messages page. */
    fun onDoorbellSync() {
        if (!paired()) return
        work.enqueueUpload()
        if (canReadSms()) work.enqueueHistory(HistoryRequest.ServerCursor, replace = false) else status.recordHistoryError("no_permission")
        runCatching { onSync() }
    }

    /** The settings button. [days] one of [HistoryRequest.DAYS_CHOICES] (0 = all). False = nothing queued. */
    fun uploadExisting(days: Int): Boolean {
        if (!paired() || days !in HistoryRequest.DAYS_CHOICES || !canReadSms()) return false
        work.enqueueHistory(HistoryRequest.DaysBack(days), replace = true)
        runCatching { onUploadExisting(days) }
        return true
    }

    fun cancelHistory() { work.cancelHistory(); status.cancelHistory(); runCatching { onCancelHistory() } }
}
