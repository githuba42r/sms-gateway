package com.a42r.smsgateway.sms

import com.a42r.smsgateway.DoorbellSealer
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.doorbell.DoorbellResult
import com.a42r.smsgateway.doorbell.WorkDoorbellActions
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.work.WorkNames
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

class FakeInboundWork : InboundWork {
    val log = mutableListOf<String>()
    override fun enqueueUpload() { log += "upload" }
    override fun enqueueHistory(request: HistoryRequest, replace: Boolean) { log += "history:${request.wire}:${if (replace) "replace" else "keep"}" }
    override fun cancelHistory() { log += "cancel" }
}

class InboundCoordinatorTest {
    private val work = FakeInboundWork()
    private var paired = true
    private var canRead = true
    private val status = InboundStatusStore(MemoryKv())
    private val c = InboundCoordinator(work, { paired }, { canRead }, status)

    @Test fun doorbellSyncFlushesTheOutboxAndUploadsNewerThanTheServerCursor() {
        c.onDoorbellSync()
        assertEquals(listOf("upload", "history:cursor:keep"), work.log)
    }

    @Test fun doorbellSyncWithoutReadSmsStillFlushesTheOutbox() {
        canRead = false
        c.onDoorbellSync()
        assertEquals(listOf("upload"), work.log)
        assertEquals("no_permission", status.historyResult()!!.error)
    }

    @Test fun unpairedIgnoresEverything() {
        paired = false
        c.onDoorbellSync(); c.onAppStart()
        assertFalse(c.uploadExisting(30))
        assertTrue(work.log.isEmpty())
    }

    @Test fun uploadExistingReplacesAnyRunningHistorySyncAndOnlyAcceptsTheChoices() {
        assertTrue(c.uploadExisting(30)); assertTrue(c.uploadExisting(0))
        assertFalse(c.uploadExisting(12))
        assertEquals(listOf("history:days:30:replace", "history:days:0:replace"), work.log)
    }

    @Test fun uploadExistingNeedsReadSms() {
        canRead = false
        assertFalse(c.uploadExisting(30)); assertTrue(work.log.isEmpty())
    }

    @Test fun cancelStopsTheWorkAndForgetsTheProgress() {
        status.beginHistory(HistoryRequest.DaysBack(30), 0L)
        c.cancelHistory()
        assertEquals(listOf("cancel"), work.log)
        assertEquals(null, status.historyProgress()); assertTrue(status.historyResult()!!.cancelled)
    }

    @Test fun appStartFlushesLeftovers() { c.onAppStart(); assertEquals(listOf("upload"), work.log) }

    @Test fun aRepeatedSyncDoorbellIsDispatchedOnce() {
        val key = ByteArray(32) { it.toByte() }
        val store = FakeStore().apply { current = Pairing("dev", "auth", Base64.getEncoder().encodeToString(key), "https://sms.example.com", "PEM", null) }
        val p = DoorbellProcessor(store, GatewayState(memKv()), WorkDoorbellActions(send = {}, sync = c::onDoorbellSync, heartbeatNow = {}))
        val bell = DoorbellSealer.doorbell(key, DoorbellSealer.json(type = "sync", pushId = "s1", serverUrl = "https://sms.example.com"))
        assertEquals(DoorbellResult.Accepted("sync"), p.process(bell))
        assertEquals(DoorbellResult.Ignored("duplicate"), p.process(bell))
        assertEquals(listOf("upload", "history:cursor:keep"), work.log)
    }

    @Test fun unpairCancelsTheInboundWorkToo() {
        assertTrue(WorkNames.UPLOAD_INBOUND in WorkNames.all); assertTrue(WorkNames.UPLOAD_INBOUND_RETRY in WorkNames.all)
        assertTrue(WorkNames.HISTORY_SYNC in WorkNames.all); assertTrue(WorkNames.HISTORY_SYNC_RETRY in WorkNames.all)
        assertEquals("upload-inbound", WorkNames.UPLOAD_INBOUND)
        assertEquals(WorkNames.all.size, WorkNames.all.toSet().size)
    }
}
