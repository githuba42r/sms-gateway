package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.heartbeat.FakeSources
import com.a42r.smsgateway.heartbeat.HeartbeatCollector
import com.a42r.smsgateway.pairing.FakeSims
import com.a42r.smsgateway.pairing.SimInfo
import com.a42r.smsgateway.sms.FakeInboundWork
import com.a42r.smsgateway.sms.HistoryRequest
import com.a42r.smsgateway.sms.InboundCoordinator
import com.a42r.smsgateway.sms.InboundStatusStore
import com.a42r.smsgateway.work.WorkNames
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsCoordinatorTest {
    private class Work : MmsWork {
        val log = mutableListOf<String>()
        override fun scanLadder(delaysS: List<Long>) { log += "ladder:$delaysS" }
        override fun scanSoon(delayS: Long) { log += "soon:$delayS" }
        override fun scanNow() { log += "now" }
        override fun enqueueHistory(request: HistoryRequest, replace: Boolean) { log += "history:${request.wire}:${if (replace) "replace" else "keep"}" }
        override fun cancelHistory() { log += "cancel" }
        override fun enqueueUpload() { log += "upload" }
    }
    private class Watcher : MmsWatcher { var on = false; var starts = 0; override fun start() { on = true; starts++ }; override fun stop() { on = false } }
    private val work = Work(); private val watcher = Watcher()
    private var paired = true; private var canRead = true
    private val c = MmsCoordinator(work, watcher, { paired }, { canRead })

    @Test fun appStartObservesScansAndUploadsWhatIsQueued() {
        c.onAppStart(); assertTrue(watcher.on); assertEquals(listOf("now", "upload"), work.log)
    }

    @Test fun aPushStartsTheScanLadder() {
        c.onPush(); assertEquals(listOf("ladder:[20, 60, 180, 600, 1800]"), work.log)
        assertTrue(MmsCoordinator.LADDER_S.zipWithNext().all { (a, b) -> a < b })
    }

    @Test fun theObserverIsDebounced() { c.onObserved(); assertEquals(listOf("soon:5"), work.log) }

    @Test fun syncAndUploadExistingQueueHistoryRuns() {
        c.onDoorbellSync(); c.uploadExisting(30); c.uploadExisting(5); c.cancelHistory()
        assertEquals(listOf("history:cursor:keep", "history:days:30:replace", "cancel"), work.log)       // 5 days is not one of the choices
    }

    @Test fun withoutReadSmsOrPairingNothingRunsAndTheObserverIsOff() {
        canRead = false; c.onAppStart(); c.onPush(); c.onObserved(); c.onDoorbellSync(); c.uploadExisting(7)
        assertTrue(work.log.isEmpty()); assertFalse(watcher.on)
        paired = false; canRead = true; c.onAppStart(); c.onPush(); assertTrue(work.log.isEmpty()); assertFalse(watcher.on)
    }

    @Test fun grantingOrRevokingReadSmsStartsAndStopsTheObserver() {
        canRead = false; c.reconcile(); assertFalse(watcher.on)
        canRead = true; c.reconcile(); assertTrue(watcher.on)
        canRead = false; c.reconcile(); assertFalse(watcher.on)
    }

    @Test fun aFailingPermissionCheckIsTreatedAsNotAllowed() {
        val bad = MmsCoordinator(work, watcher, { throw IllegalStateException() }, { true }); bad.onPush(); assertTrue(work.log.isEmpty())
    }

    // ---- the existing SMS triggers also run MMS ----
    @Test fun theSyncDoorbellAndTheSettingsButtonAlsoReachMms() {
        val inbound = FakeInboundWork(); val seen = mutableListOf<String>()
        val ic = InboundCoordinator(inbound, { true }, { true }, InboundStatusStore(MemoryKv()), { seen += "sync" }, { seen += "days:$it" }, { seen += "cancel" })
        ic.onDoorbellSync(); ic.uploadExisting(30); ic.uploadExisting(3); ic.cancelHistory()
        assertEquals(listOf("sync", "days:30", "cancel"), seen)
        // a failing MMS side never breaks the SMS side
        val ic2 = InboundCoordinator(inbound, { true }, { true }, InboundStatusStore(MemoryKv()), { error("x") }, { error("x") }, { error("x") })
        ic2.onDoorbellSync(); assertTrue(ic2.uploadExisting(7)); ic2.cancelHistory()
    }

    // ---- WAP push ----
    @Test fun onlyNotificationsAndUnknownFormatsTriggerAScan() {
        assertTrue(MmsPush.shouldScan(null)); assertTrue(MmsPush.shouldScan(ByteArray(0)))
        assertTrue(MmsPush.shouldScan(byteArrayOf(0x8C.toByte(), 0x82.toByte(), 0x98.toByte())))                    // m-notification-ind
        assertTrue(MmsPush.shouldScan(byteArrayOf(0x01, 0x06, 0x8C.toByte(), 0x82.toByte())))                        // behind a short WSP prefix
        assertFalse(MmsPush.shouldScan(byteArrayOf(0x8C.toByte(), 0x86.toByte(), 0x98.toByte())))                    // m-delivery-ind
        assertFalse(MmsPush.shouldScan(byteArrayOf(0x8C.toByte(), 0x88.toByte())))                                   // m-read-orig-ind
        assertTrue(MmsPush.shouldScan(byteArrayOf(1, 2, 3)))
    }

    // ---- capabilities, settings, names ----
    @Test fun capsFollowThePermissionsAndTheBetaSwitch() {
        assertEquals(emptyList<String>(), MmsCaps.compute(false, false, false))
        assertEquals(listOf("mms_recv"), MmsCaps.compute(true, true, false))
        assertEquals(listOf("mms_recv", "mms_send"), MmsCaps.compute(true, true, true))
        assertEquals(listOf("mms_send"), MmsCaps.compute(false, true, true))
        assertEquals(listOf("mms_recv"), MmsCaps.compute(true, false, true))                // sending needs SEND_SMS
    }

    @Test fun sendingIsOffByDefaultAndTheSwitchTellsTheServerSoon() {
        var changes = 0
        val s = MmsSettings(MemoryKv()) { changes++ }
        assertFalse(s.sendEnabled); assertTrue(s.historyWifiOnly)
        s.sendEnabled = true; s.sendEnabled = true; assertTrue(s.sendEnabled); assertEquals(1, changes)
        s.historyWifiOnly = false; assertFalse(s.historyWifiOnly)
        s.reset(); assertFalse(s.sendEnabled); assertEquals(2, changes)
    }

    @Test fun carrierLimitsMustBePlausible() {
        assertEquals(307_200, MmsLimits.plausible(307_200)); assertNull(MmsLimits.plausible(0)); assertNull(MmsLimits.plausible(-1)); assertNull(MmsLimits.plausible(10)); assertNull(MmsLimits.plausible(null))
    }

    @Test fun theHeartbeatPayloadCarriesTheCapsAndTheSimLimit() {
        val sims = FakeSims(listOf(SimInfo(1, "+61400000001", "A", 307_200)))
        var caps = listOf("mms_recv")
        val c = HeartbeatCollector(FakeSources(), sims, caps = { caps }) { 3600 }
        assertEquals(listOf("mms_recv"), c.collect().caps); assertEquals(307_200, c.collect().sims!!.single().mmsMaxBytes)
        caps = emptyList(); assertEquals(emptyList<String>(), c.collect().caps)
        assertEquals(emptyList<String>(), HeartbeatCollector(FakeSources(), sims) { 3600 }.collect().caps)              // older callers
    }

    @Test fun everyMmsWorkNameIsCancelledOnUnpairAndUnique() {
        val mms = listOf(WorkNames.MMS_SCAN, WorkNames.MMS_SCAN_OBSERVER, WorkNames.MMS_SCAN_WAITING, WorkNames.MMS_UPLOAD, WorkNames.MMS_UPLOAD_RETRY,
            WorkNames.MMS_UPLOAD_WIFI, WorkNames.MMS_HISTORY, WorkNames.MMS_HISTORY_RETRY) + (0 until WorkNames.MMS_LADDER_RUNGS).map { WorkNames.mmsLadder(it) }
        mms.forEach { assertTrue(it, it in WorkNames.all) }
        assertEquals(WorkNames.all.size, WorkNames.all.toSet().size); assertEquals(MmsCoordinator.LADDER_S.size, WorkNames.MMS_LADDER_RUNGS)
    }
}
