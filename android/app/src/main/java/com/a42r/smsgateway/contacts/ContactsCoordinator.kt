package com.a42r.smsgateway.contacts

import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy

/** The WorkManager side of contacts sync (bound to [com.a42r.smsgateway.work.WorkScheduler] in AppModule; faked in tests). */
interface ContactsWork {
    /** Daily periodic work, KEEP. */
    fun schedulePeriodic()
    fun cancelPeriodic()
    /** Expedited one-time `contacts-sync`, KEEP: a request while one is queued or running does not start a second. */
    fun enqueueNow()
    /** The observer's own unique work (KEEP): uploads only if the snapshot differs from the last one the server accepted. */
    fun enqueueIfChanged()
    /** Queued and running one-time work (not the periodic). */
    fun cancelAll()
}

/** Registers / unregisters the debounced ContentObserver (only meaningful while the process lives). */
interface ContactsWatching { fun start(); fun stop() }

/** The scheduling constants as data, so a test can pin them. */
object ContactsWorkSpec {
    const val NOW_NAME = "contacts-sync"
    const val PERIODIC_NAME = "contacts-sync-periodic"
    const val RETRY_NAME = "contacts-sync-retry"
    /** Separate from [NOW_NAME], so a queued observer run can never swallow a button press or doorbell (which always upload). */
    const val OBSERVER_NAME = "contacts-sync-observer"
    const val PERIOD_HOURS = 24L
    const val FLEX_HOURS = 2L
    val PERIODIC_POLICY = ExistingPeriodicWorkPolicy.KEEP
    val NOW_POLICY = ExistingWorkPolicy.KEEP
    const val OBSERVER_DEBOUNCE_MS = 30_000L
    const val OBSERVER_MIN_GAP_MS = 15 * 60_000L
}

/**
 * Decides WHEN contacts are synced. There is no opt-in switch: READ_CONTACTS granted + paired = sync. Without the permission nothing
 * is scheduled, nothing is asked again here (the Setup checklist shows the state, once, and does not nag).
 * Triggers: pairing, permission granted later, daily periodic, the `contacts` doorbell, a debounced content observer, the button.
 */
class ContactsCoordinator(
    private val canRead: () -> Boolean,
    private val isPaired: () -> Boolean,
    private val work: ContactsWork,
    private val watcher: ContactsWatching,
    private val store: ContactsSyncStore,
    private val now: () -> Long = { System.currentTimeMillis() },
) {
    private fun active() = isPaired() && canRead()

    private fun start(syncNow: Boolean) {
        work.schedulePeriodic(); watcher.start()
        if (syncNow) work.enqueueNow()
    }

    private fun stopAll(cancelQueued: Boolean) {
        work.cancelPeriodic(); if (cancelQueued) work.cancelAll(); watcher.stop()
    }

    /** A pairing just succeeded: sync at once if the permission is already granted. */
    fun onPaired() {
        store.permissionWas = canRead()
        if (canRead()) start(true) else stopAll(false)
    }

    /** Every process start (and so every doorbell cold start): assert the schedule, sync now only if never synced. */
    fun onAppStart() {
        store.permissionWas = canRead()
        if (active()) start(store.lastResult() == null) else stopAll(false)
    }

    /** Resume / permission dialog answered: act only on a change of the permission (a plain resume does nothing). */
    fun reconcilePermission() {
        if (!isPaired()) return
        val now = canRead(); val was = store.permissionWas
        store.permissionWas = now
        when {
            was == null || was == now -> return
            now -> start(true)
            else -> stopAll(true)
        }
    }

    /** The worker found the permission gone. */
    fun onPermissionLost() { store.permissionWas = false; stopAll(false) }

    /** The `contacts` doorbell (web "Sync contacts" button). */
    fun onDoorbell() { if (active()) work.enqueueNow() }

    /**
     * Debounced ContactsContract change: at most one run per 15 minutes, and it uploads only if the address book really changed
     * (sync adapters touch it all day without changing anything). The daily periodic run still uploads unconditionally.
     */
    fun onContactsChanged() {
        if (!active()) return
        val last = store.lastObserverTriggerMs; val t = now()
        if (last != null && t - last < ContactsWorkSpec.OBSERVER_MIN_GAP_MS) return
        store.lastObserverTriggerMs = t
        work.enqueueIfChanged()
    }

    /** The "Sync contacts now" button. False = nothing queued because the permission or the pairing is missing. */
    fun syncNow(): Boolean { if (!active()) return false; work.enqueueNow(); return true }
}
