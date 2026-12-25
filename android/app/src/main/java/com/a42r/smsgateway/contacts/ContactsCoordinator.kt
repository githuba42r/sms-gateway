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
    /** Arms the content-URI trigger work (KEEP: a pending trigger is never reset by an app start). Fires even when the process is dead. */
    fun armTrigger()
    /** Re-arms from inside the trigger worker's own run (the trigger work is one-shot per fire). */
    fun rearmTrigger()
    /** Cancels the trigger work and a pending trailing run; the counterpart of every [cancelPeriodic]. */
    fun cancelTrigger()
    /** A delayed if-changed upload (unique, KEEP): the trailing run that makes sure the last edit of a burst is uploaded. */
    fun enqueueTrailing(delayMs: Long)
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
    /** Content-URI trigger work (one-shot per fire, re-armed by itself) and the delayed trailing run of the throttle. */
    const val TRIGGER_NAME = "contacts-sync-trigger"
    const val TRAILING_NAME = "contacts-sync-trailing"
    /** In-process observer debounce (the app is open, so be quick). */
    const val OBSERVER_DEBOUNCE_MS = 5_000L
    /** WorkManager content trigger: quiet period after the last change, and the longest a steady stream of changes may delay the run. */
    const val TRIGGER_UPDATE_DELAY_S = 4L
    const val TRIGGER_MAX_DELAY_S = 30L
}

/**
 * Spacing of event-driven (observer / trigger) uploads. The server accepts 12 new snapshots per device per hour, and the daily run,
 * the web button and web-edit write-backs share that budget, so event-driven runs get at most [MAX_PER_HOUR], at least [MIN_GAP_MS]
 * apart. A run that is too early is deferred (never dropped): the caller schedules ONE trailing run that reads the book as it is then.
 */
object ContactsThrottle {
    const val MIN_GAP_MS = 60_000L
    const val MAX_PER_HOUR = 8
    const val WINDOW_MS = 3_600_000L

    sealed class Decision { object Run : Decision(); data class Defer(val delayMs: Long) : Decision() }

    /** [recent] = start times (a planned trailing run counts at its planned time) of earlier event-driven runs. */
    fun decide(nowMs: Long, recent: List<Long>): Decision {
        val inWindow = recent.filter { it > nowMs - WINDOW_MS }.sorted()
        var earliest = nowMs
        if (inWindow.isNotEmpty()) earliest = maxOf(earliest, inWindow.last() + MIN_GAP_MS)
        if (inWindow.size >= MAX_PER_HOUR) earliest = maxOf(earliest, inWindow[inWindow.size - MAX_PER_HOUR] + WINDOW_MS)
        return if (earliest <= nowMs) Decision.Run else Decision.Defer(earliest - nowMs)
    }

    fun prune(nowMs: Long, recent: List<Long>): List<Long> = recent.filter { it > nowMs - WINDOW_MS }.sorted().takeLast(MAX_PER_HOUR + 1)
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
        work.schedulePeriodic(); work.armTrigger(); watcher.start()
        if (syncNow) work.enqueueNow()
    }

    private fun stopAll(cancelQueued: Boolean) {
        work.cancelPeriodic(); work.cancelTrigger(); store.trailingAtMs = null
        if (cancelQueued) work.cancelAll(); watcher.stop()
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
     * A ContactsContract change (the in-process observer, or the WorkManager content trigger when the process was dead). Uploads only
     * if the address book really changed (sync adapters touch it all day). Throttled by [ContactsThrottle]: too early means ONE
     * trailing run, so a burst of edits costs at most [ContactsThrottle.MAX_PER_HOUR] uploads an hour and the last edit is never lost.
     */
    fun onContactsChanged() {
        if (!active()) return
        val t = now()
        val pending = store.trailingAtMs
        if (pending != null && pending > t) return            // the trailing run reads the book when it runs, so it sees this edit too
        when (val d = ContactsThrottle.decide(t, store.triggerTimes())) {
            ContactsThrottle.Decision.Run -> { store.addTrigger(t, t); work.enqueueIfChanged() }
            is ContactsThrottle.Decision.Defer -> {
                val at = t + d.delayMs
                store.trailingAtMs = at; store.addTrigger(at, t); work.enqueueTrailing(d.delayMs)
            }
        }
    }

    /** The content-URI trigger worker fired: handle the change, then re-arm for the next one (only while syncing is still allowed). */
    fun onContentTrigger() {
        if (!active()) return
        onContactsChanged(); work.rearmTrigger()
    }

    /** The "Sync contacts now" button. False = nothing queued because the permission or the pairing is missing. */
    fun syncNow(): Boolean { if (!active()) return false; work.enqueueNow(); return true }
}
