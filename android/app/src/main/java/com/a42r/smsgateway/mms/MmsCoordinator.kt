package com.a42r.smsgateway.mms

import com.a42r.smsgateway.sms.HistoryRequest

/** The WorkManager side of MMS (bound to [com.a42r.smsgateway.work.WorkScheduler] in AppModule; faked in tests). */
interface MmsWork {
    /** Unique `mms-scan-r<i>` runs after each delay (REPLACE: a new push restarts the ladder). */
    fun scanLadder(delaysS: List<Long>)
    /** Unique debounced `mms-scan-observer` run. */
    fun scanSoon(delayS: Long)
    /** Unique `mms-scan` run now. */
    fun scanNow()
    fun enqueueHistory(request: HistoryRequest, replace: Boolean)
    fun cancelHistory()
    fun enqueueUpload()
}

/** Watches the telephony provider's MMS/SMS tables while the process lives. */
interface MmsWatcher { fun start(); fun stop() }

/**
 * Decides WHEN MMS work runs. MMS are read from the provider with READ_SMS after the default messaging app has downloaded them:
 * a WAP push (RECEIVE_MMS, optional) starts a ladder of scans (+20 s ... +30 min), a ContentObserver triggers one while the process lives,
 * app start and the periodic safety net cover the rest. Nothing here downloads, writes or deletes an MMS. Unpaired or without READ_SMS: nothing runs.
 */
class MmsCoordinator(
    private val work: MmsWork,
    private val watcher: MmsWatcher,
    private val isPaired: () -> Boolean,
    private val canRead: () -> Boolean,
) {
    private fun active() = runCatching { isPaired() }.getOrDefault(false) && runCatching { canRead() }.getOrDefault(false)

    /** Every process start: observe, scan once (anything received while the process was dead), and upload what is still queued. */
    fun onAppStart() { if (active()) { watcher.start(); work.scanNow(); work.enqueueUpload() } else watcher.stop() }

    /** The app came to the foreground: a granted or revoked READ_SMS starts or stops the observer. */
    fun reconcile() { if (active()) watcher.start() else watcher.stop() }

    /** A WAP push announced an MMS: the default app is about to download it. */
    fun onPush() { if (active()) work.scanLadder(LADDER_S) }

    fun onObserved() { if (active()) work.scanSoon(DEBOUNCE_S) }

    /** The `sync` doorbell (web Resync). */
    fun onDoorbellSync() { if (active()) work.enqueueHistory(HistoryRequest.ServerCursor, replace = false) }

    /** The settings button "Upload existing messages". */
    fun uploadExisting(days: Int) { if (active() && days in HistoryRequest.DAYS_CHOICES) work.enqueueHistory(HistoryRequest.DaysBack(days), replace = true) }

    fun cancelHistory() = work.cancelHistory()

    companion object {
        /** After the push: the default app usually has the MMS within a minute, a weak network can take much longer. */
        val LADDER_S = listOf(20L, 60L, 180L, 600L, 1800L)
        const val DEBOUNCE_S = 5L
    }
}

/** Is this WAP push body worth a scan? An `m-notification-ind` (0x8C 0x82) is; a push that is clearly another MMS PDU type (delivery or read report) is not. */
object MmsPush {
    fun shouldScan(data: ByteArray?): Boolean {
        if (data == null) return true                       // unknown format: a scan is cheap
        for (i in 0 until minOf(data.size - 1, 8)) {
            if ((data[i].toInt() and 0xFF) == 0x8C) return (data[i + 1].toInt() and 0xFF) == 0x82
        }
        return true
    }
}
