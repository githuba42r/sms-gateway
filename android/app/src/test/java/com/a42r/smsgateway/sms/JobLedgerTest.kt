package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.PartKind
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.Segments
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JobLedgerTest {
    private val kv = memKv()
    private val ledger = JobLedger(kv, runId = "run-1") { 100L }
    private val OK = -1

    private fun started(parts: Int = 3) { assertTrue(ledger.start("j", parts, 220)); ledger.markDispatched("j") }

    @Test fun startIsExclusive() { assertTrue(ledger.start("j", 1, 5)); assertFalse(ledger.start("j", 1, 5)) }

    @Test fun threeSentCallbacksRollIntoOneSentReport() {
        started()
        assertNull(ledger.applyPart("j", PartKind.SENT, 0, OK)!!.desired)
        assertNull(ledger.applyPart("j", PartKind.SENT, 2, OK)!!.desired)
        val r = ledger.applyPart("j", PartKind.SENT, 1, OK)!!
        assertEquals("sent", r.desired)
        assertEquals(Segments(3, 3, 0, 0), r.segments())
    }

    @Test fun allDeliveredBecomesDelivered() {
        started(2)
        ledger.applyPart("j", PartKind.SENT, 0, OK); ledger.applyPart("j", PartKind.SENT, 1, OK)
        ledger.applyPart("j", PartKind.DELIVERED, 0, OK)
        assertEquals("sent", ledger.get("j")!!.desired)
        val r = ledger.applyPart("j", PartKind.DELIVERED, 1, OK)!!
        assertEquals("delivered", r.desired); assertEquals(Segments(2, 0, 2, 0), r.segments())
    }

    @Test fun partialFailureFailsTheJobAndStaysFailed() {
        started()
        ledger.applyPart("j", PartKind.SENT, 0, OK)
        val f = ledger.applyPart("j", PartKind.SENT, 1, 4)!!
        assertEquals("failed", f.desired); assertEquals("no_service", f.reason)
        assertEquals(Segments(3, 1, 0, 1), f.segments())
        val later = ledger.applyPart("j", PartKind.SENT, 2, OK)!!
        assertEquals("failed", later.desired)
        assertEquals("failed", ledger.applyPart("j", PartKind.DELIVERED, 0, OK)!!.desired)
    }

    @Test fun duplicateCallbacksAreIdempotent() {
        started(1)
        ledger.applyPart("j", PartKind.SENT, 0, OK); val a = ledger.get("j")
        ledger.applyPart("j", PartKind.SENT, 0, OK)
        assertEquals(a, ledger.get("j"))
    }

    @Test fun callbackForUnknownJobOrBadIndexIgnored() {
        assertNull(ledger.applyPart("nope", PartKind.SENT, 0, OK))
        started(1)
        assertEquals(null, ledger.applyPart("j", PartKind.SENT, 5, OK)!!.desired)
    }

    @Test fun deliveryBeforeSentStillCountsSentFirst() {
        started(1)
        assertEquals("delivered", ledger.applyPart("j", PartKind.DELIVERED, 0, OK)!!.desired)
    }

    @Test fun pendingUntilReported() {
        started(1)
        ledger.applyPart("j", PartKind.SENT, 0, OK)
        assertEquals(listOf("j"), ledger.pendingReports().map { it.jobId })
        ledger.markReported("j", "sent")
        assertTrue(ledger.pendingReports().isEmpty())
        ledger.applyPart("j", PartKind.DELIVERED, 0, OK)
        assertEquals(listOf("j"), ledger.pendingReports().map { it.jobId })
    }

    @Test fun interruptedIsStartedButNeverDispatched() {
        val dead = JobLedger(kv, runId = "run-dead") { 100L }
        dead.start("a", 1, 9); dead.start("b", 1, 9); dead.markDispatched("b")
        assertEquals(listOf("a"), ledger.interrupted().map { it.jobId })
    }

    @Test fun terminalFailureCreatesRecordWithReason() {
        ledger.fail("x", "permission_denied", leaseExpires = 5)
        assertEquals("failed", ledger.get("x")!!.desired)
        assertEquals("permission_denied", ledger.get("x")!!.reason)
        assertFalse(ledger.start("x", 1, 5))
    }

    @Test fun abandonDropsDesired() {
        ledger.start("a", 1, 9); ledger.abandon("a")
        assertTrue(ledger.interrupted().isEmpty()); assertTrue(ledger.pendingReports().isEmpty()); assertTrue(ledger.exists("a"))
    }

    @Test fun historyIsBounded() {
        var t = 0L
        val l = JobLedger(memKv()) { ++t }
        for (n in 0 until 400) l.start("j$n", 1, 1)
        assertTrue(l.size() <= 250)
        assertTrue(l.exists("j399"))
    }

    @Test fun survivesReopen() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        assertEquals("sent", JobLedger(kv) { 100L }.get("j")!!.desired)
    }

    // ---- B2: delivery report status (TP-ST) ----
    @Test fun deliveredPduStatusDelivers() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        assertEquals("delivered", ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x00)!!.desired)
    }

    @Test fun pendingPduStatusIsIgnoredEntirely() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        val before = ledger.get("j")
        val r = ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x22)
        assertEquals(before, r); assertEquals("sent", ledger.get("j")!!.desired)
    }

    @Test fun permanentFailurePduStatusFailsTheJobWithDeliveryFailed() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        val r = ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x46)!!
        assertEquals("failed", r.desired); assertEquals("delivery_failed", r.reason); assertEquals(Segments(1, 0, 0, 1), r.segments())
    }

    @Test fun withoutAPduTheResultCodeAloneDecidesAsBefore() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        assertEquals("delivered", ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = null)!!.desired)
    }

    @Test fun mixedPartsRollUp_oneDeliveredOnePendingOneFailed() {
        started(3)
        for (i in 0..2) ledger.applyPart("j", PartKind.SENT, i, OK)
        ledger.applyPart("j", PartKind.DELIVERED, 0, OK, 0x00); ledger.applyPart("j", PartKind.DELIVERED, 1, OK, 0x30)
        assertEquals("sent", ledger.get("j")!!.desired)
        assertEquals("failed", ledger.applyPart("j", PartKind.DELIVERED, 2, OK, 0x41)!!.desired)
    }

    // ---- B3/B5 ----
    @Test fun markersCarryTheRunIdAndOnlyOtherRunsAreInterrupted() {
        ledger.start("mine", 1, 5)
        JobLedger(kv, runId = "run-0") { 100L }.start("theirs", 1, 5)
        assertEquals(listOf("theirs"), ledger.interrupted().map { it.jobId })
    }

    @Test fun startReturnsFalseAndLeavesNoSendPermissionWhenTheCommitFails() {
        val failing = object : com.a42r.smsgateway.data.KeyValueStore by kv { override fun put(key: String, value: String) = false }
        assertFalse(JobLedger(failing, runId = "r") { 100L }.start("x", 1, 5))
    }

    @Test fun clearForgetsEverythingIncludingPendingReports() {
        started(1); ledger.fail("k", "x", 1)
        ledger.clear()
        assertEquals(0, ledger.size()); assertTrue(ledger.pendingReports().isEmpty())
    }

    @Test fun pendingThenFinalStatusOnTheSamePart() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x21)          // SC still trying: no change
        assertEquals("sent", ledger.get("j")!!.desired); assertEquals("S", ledger.get("j")!!.parts)
        val r = ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x00)!!
        assertEquals("delivered", r.desired); assertEquals("D", r.parts)
    }

    @Test fun pendingThenPermanentFailureOnTheSamePart() {
        started(1); ledger.applyPart("j", PartKind.SENT, 0, OK)
        ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x30)
        assertEquals("failed", ledger.applyPart("j", PartKind.DELIVERED, 0, OK, tpStatus = 0x62)!!.desired)
    }

    @Test fun abandonKeepsAKnownResult() {
        // Process died after SmsManager but before markDispatched; the part callbacks arrived in the next run.
        val other = JobLedger(kv, runId = "run-0") { 100L }
        assertTrue(other.start("k", 2, 220))
        ledger.applyPart("k", PartKind.SENT, 0, OK); ledger.applyPart("k", PartKind.SENT, 1, OK)
        assertEquals(listOf("k"), ledger.interrupted().map { it.jobId })
        ledger.abandon("k")
        assertEquals("sent", ledger.get("k")!!.desired)                             // the known result is still reported
        assertEquals(listOf("k"), ledger.pendingReports().map { it.jobId })
        assertTrue(ledger.interrupted().isEmpty())                                  // and it is no longer "interrupted"
    }

    @Test fun abandonWithSomePartsKnownKeepsThePartsAndStopsBeingInterrupted() {
        val other = JobLedger(kv, runId = "run-0") { 100L }
        assertTrue(other.start("k", 2, 220))
        ledger.applyPart("k", PartKind.SENT, 0, OK)
        ledger.abandon("k")
        assertEquals("S-", ledger.get("k")!!.parts); assertTrue(ledger.interrupted().isEmpty())
        assertEquals("sent", ledger.applyPart("k", PartKind.SENT, 1, OK)!!.desired)
    }
}
