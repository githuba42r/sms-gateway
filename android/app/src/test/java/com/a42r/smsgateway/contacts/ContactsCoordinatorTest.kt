package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.memKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactsCoordinatorTest {
    private val log = mutableListOf<String>()
    private var permission = true
    private var paired = true
    private var clock = 10_000_000L
    private val store = ContactsSyncStore(memKv())
    private val work = object : ContactsWork {
        override fun schedulePeriodic() { log += "periodic" }
        override fun cancelPeriodic() { log += "cancelPeriodic" }
        override fun enqueueNow() { log += "now" }
        override fun enqueueIfChanged() { log += "ifChanged" }
        override fun cancelAll() { log += "cancelAll" }
        override fun armTrigger() { log += "arm" }
        override fun rearmTrigger() { log += "rearm" }
        override fun cancelTrigger() { log += "cancelTrigger" }
        override fun enqueueTrailing(delayMs: Long) { log += "trailing:$delayMs" }
    }
    private val watcher = object : ContactsWatching { override fun start() { log += "watch" }; override fun stop() { log += "unwatch" } }
    private val c = ContactsCoordinator({ permission }, { paired }, work, watcher, store, { clock })

    @Test fun afterPairingWithPermissionSchedulesPeriodicWatchesAndSyncsNow() {
        c.onPaired(); assertEquals(listOf("periodic", "arm", "watch", "now"), log)
    }

    @Test fun afterPairingWithoutPermissionDoesNothingAndDoesNotNag() {
        permission = false; c.onPaired(); assertEquals(listOf("cancelPeriodic", "cancelTrigger", "unwatch"), log)
    }

    @Test fun grantingLaterStartsSyncOnceAndRevokingStopsEverything() {
        permission = false; c.onAppStart(); log.clear()
        permission = true; c.reconcilePermission(); assertEquals(listOf("periodic", "arm", "watch", "now"), log)
        log.clear(); c.reconcilePermission(); assertEquals(emptyList<String>(), log)            // resume without a change: nothing
        permission = false; c.reconcilePermission(); assertEquals(listOf("cancelPeriodic", "cancelTrigger", "cancelAll", "unwatch"), log)
        log.clear(); c.reconcilePermission(); assertEquals(emptyList<String>(), log)
    }

    @Test fun permissionLostDuringARunCancelsWorkAndWatcher() {
        c.onAppStart(); log.clear(); permission = false; c.onPermissionLost()
        assertEquals(listOf("cancelPeriodic", "cancelTrigger", "unwatch"), log); log.clear(); permission = true; c.reconcilePermission(); assertTrue("now" in log)
    }

    @Test fun appStartKeepsPeriodicAndSyncsOnlyIfNeverSynced() {
        c.onAppStart(); assertEquals(listOf("periodic", "arm", "watch", "now"), log)
        store.record(ContactsSyncResult(1, 5, true, false, null)); log.clear(); c.onAppStart(); assertEquals(listOf("periodic", "arm", "watch"), log)
    }

    @Test fun appStartWhenUnpairedSchedulesNothing() { paired = false; c.onAppStart(); assertEquals(listOf("cancelPeriodic", "cancelTrigger", "unwatch"), log) }

    @Test fun doorbellEnqueuesOnlyWithPermissionAndPairing() {
        c.onDoorbell(); assertEquals(listOf("now"), log)
        log.clear(); permission = false; c.onDoorbell(); assertEquals(emptyList<String>(), log)
        permission = true; paired = false; c.onDoorbell(); assertEquals(emptyList<String>(), log)
    }

    @Test fun firstChangeUploadsAtOnceAndAnEarlyOneGetsOneTrailingRun() {
        c.onContactsChanged(); assertEquals(listOf("ifChanged"), log)
        clock += 10_000L; c.onContactsChanged(); assertEquals(listOf("ifChanged", "trailing:50000"), log)
        clock += 5_000L; c.onContactsChanged(); assertEquals("a third edit rides on the pending trailing run", 2, log.size)
        clock += 50_000L; c.onContactsChanged(); assertEquals(listOf("ifChanged", "trailing:50000", "trailing:55000"), log)
        assertTrue(ContactsWorkSpec.OBSERVER_NAME in com.a42r.smsgateway.work.WorkNames.all)
        assertTrue(ContactsWorkSpec.TRIGGER_NAME in com.a42r.smsgateway.work.WorkNames.all && ContactsWorkSpec.TRAILING_NAME in com.a42r.smsgateway.work.WorkNames.all)
    }

    @Test fun contentTriggerQueuesTheUploadAndRearmsOnlyWhileActive() {
        c.onContentTrigger(); assertEquals(listOf("ifChanged", "rearm"), log)
        log.clear(); permission = false; c.onContentTrigger(); assertEquals(emptyList<String>(), log)
        permission = true; paired = false; c.onContentTrigger(); assertEquals(emptyList<String>(), log)
    }

    @Test fun losingTheSyncStopsTheTriggerAndForgetsAPendingTrailingRun() {
        c.onContactsChanged(); clock += 1_000L; c.onContactsChanged()
        assertTrue(store.trailingAtMs != null); log.clear()
        c.onPermissionLost(); assertEquals(listOf("cancelPeriodic", "cancelTrigger", "unwatch"), log); assertEquals(null, store.trailingAtMs)
    }

    @Test fun observerIgnoredWithoutPermission() { permission = false; c.onContactsChanged(); assertEquals(emptyList<String>(), log) }

    @Test fun syncNowButtonAnswersWhetherItQueuedAnything() {
        assertTrue(c.syncNow()); assertEquals(listOf("now"), log)
        permission = false; log.clear(); assertFalse(c.syncNow()); assertEquals(emptyList<String>(), log)
    }

    @Test fun periodicSpecIsDailyWithTwoHoursFlexAndKeep() {
        assertEquals(24L, ContactsWorkSpec.PERIOD_HOURS); assertEquals(2L, ContactsWorkSpec.FLEX_HOURS)
        assertEquals(androidx.work.ExistingPeriodicWorkPolicy.KEEP, ContactsWorkSpec.PERIODIC_POLICY)
        assertEquals(androidx.work.ExistingWorkPolicy.KEEP, ContactsWorkSpec.NOW_POLICY)
        assertEquals("contacts-sync", ContactsWorkSpec.NOW_NAME); assertTrue(ContactsWorkSpec.PERIODIC_NAME != ContactsWorkSpec.NOW_NAME)
    }
}
