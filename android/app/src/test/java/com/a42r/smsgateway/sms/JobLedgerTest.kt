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
    private val ledger = JobLedger(kv) { 100L }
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
        ledger.start("a", 1, 9); ledger.start("b", 1, 9); ledger.markDispatched("b")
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
}
