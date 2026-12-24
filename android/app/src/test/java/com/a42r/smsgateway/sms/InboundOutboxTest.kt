package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.MemoryKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class InboundOutboxTest {
    private val dao = FakeOutboxDao()
    private val clock = Clock()
    private val status = InboundStatusStore(MemoryKv(), clock::now)
    private val outbox = testOutbox(dao, status, clock)

    // ---- idempotency key ----

    @Test fun keyIsStableLowercaseHexAndFitsTheServerLimit() {
        val k = InboundKey.of("in", "+61400000001", 1_700_000_000_000L, "hello", 3)
        assertEquals(k, InboundKey.of("in", "+61400000001", 1_700_000_000_000L, "hello", 3))
        assertTrue(Regex("[0-9a-f]{64}").matches(k))
        // Pinned: a change of the derivation would re-upload every message as new on the next resync.
        assertEquals(InboundKey.of("in", "+61400000001", 1_700_000_000_000L, "hello", 3), sms(0, body = "hello", ts = 1_700_000_000_000L, sub = 3).key)
    }

    @Test fun everyFieldChangesTheKeyAndFieldsCannotBeShiftedIntoEachOther() {
        val base = InboundKey.of("in", "+61400000001", 5L, "hello", 1)
        assertNotEquals(base, InboundKey.of("out", "+61400000001", 5L, "hello", 1))
        assertNotEquals(base, InboundKey.of("in", "+61400000002", 5L, "hello", 1))
        assertNotEquals(base, InboundKey.of("in", "+61400000001", 6L, "hello", 1))
        assertNotEquals(base, InboundKey.of("in", "+61400000001", 5L, "hellO", 1))
        assertNotEquals(base, InboundKey.of("in", "+61400000001", 5L, "hello", 2))
        assertNotEquals(base, InboundKey.of("in", "+61400000001", 5L, "hello", null))
        assertNotEquals(InboundKey.of("in", "a|b", 5L, "c", 1), InboundKey.of("in", "a", 5L, "b|c", 1))
    }

    // ---- durability and dedupe ----

    @Test fun recordedMessagesStayUntilAcknowledged() {
        assertEquals(2, outbox.record("dev", listOf(sms(1), sms(2))))
        assertEquals(listOf(sms(1).key, sms(2).key), outbox.pending("dev", 100).map { it.key })
        outbox.ack(listOf(sms(1).key))
        assertEquals(listOf(sms(2).key), outbox.pending("dev", 100).map { it.key })
        assertEquals("acked", dao.ledger[sms(1).key]!!.status)
        assertEquals("pending", dao.ledger[sms(2).key]!!.status)
    }

    @Test fun ackDeletesTheContentButKeepsOnlyKeyTimeAndStatus() {
        outbox.record("dev", listOf(sms(1, body = "secret")))
        outbox.ack(listOf(sms(1).key.let { sms(1, body = "secret").key }))
        assertTrue(dao.outbox.isEmpty())
        val l = dao.ledger.values.single()
        assertFalse(l.toString().contains("secret")); assertFalse(l.toString().contains("+61400000001"))
    }

    @Test fun aRedeliveredBroadcastIsRecordedOnceAndAnAlreadyUploadedOneIsNotRequeued() {
        assertEquals(1, outbox.record("dev", listOf(sms(1))))
        assertEquals(0, outbox.record("dev", listOf(sms(1))))
        outbox.ack(listOf(sms(1).key))
        assertEquals(0, outbox.record("dev", listOf(sms(1))))
        assertTrue(outbox.pending("dev", 100).isEmpty())
    }

    @Test fun pendingIsOldestFirstByMessageTime() {
        outbox.record("dev", listOf(sms(3), sms(1)))
        clock.ms += 10
        outbox.record("dev", listOf(sms(2)))
        assertEquals(listOf(1, 2, 3).map { sms(it).key }, outbox.pending("dev", 100).map { it.key })
        assertEquals(listOf(sms(1).key, sms(2).key), outbox.pending("dev", 2).map { it.key })
    }

    @Test fun rowsOfAnotherPairingAreNeverOfferedAndArePurged() {
        outbox.record("old", listOf(sms(1)))
        outbox.record("dev", listOf(sms(2)))
        assertEquals(listOf(sms(2).key), outbox.pending("dev", 100).map { it.key })
        assertEquals(1, dao.outbox.size)
    }

    @Test fun aFailedWriteThrowsSoTheCallerKnowsNothingWasStored() {
        dao.failWrites = true
        val r = runCatching { outbox.record("dev", listOf(sms(1))) }
        assertTrue(r.isFailure)
    }

    @Test fun parkDeletesTheContentAndCountsIt() {
        outbox.record("dev", listOf(sms(1), sms(2)))
        outbox.park(listOf(sms(1).key), "bad_body")
        assertEquals(listOf(sms(2).key), outbox.pending("dev", 100).map { it.key })
        assertEquals("parked", dao.ledger[sms(1).key]!!.status)
        assertEquals(1, status.parkedTotal); assertEquals("bad_body", status.lastUpload()?.error)
    }

    @Test fun clearForgetsOutboxAndLedger() {
        outbox.record("dev", listOf(sms(1))); outbox.ack(listOf(sms(1).key)); outbox.record("dev", listOf(sms(2)))
        outbox.clear()
        assertTrue(dao.outbox.isEmpty()); assertTrue(dao.ledger.isEmpty()); assertEquals(0, outbox.count())
    }

    // ---- cap ----

    @Test fun overTheCapTheOldestAreDroppedCountedAndReceptionNeverBlocks() {
        val small = testOutbox(dao, status, clock, cap = 3)
        small.record("dev", (1..3).map { sms(it) })
        assertEquals(1, small.record("dev", listOf(sms(4))))
        assertEquals((2..4).map { sms(it).key }, small.pending("dev", 100).map { it.key })
        assertEquals("dropped", dao.ledger[sms(1).key]!!.status)
        small.record("dev", listOf(sms(5), sms(6)))
        assertEquals(3, small.count())
        assertEquals(3, status.droppedTotal); assertEquals(3, status.droppedUnseen)
        status.dismissDropped()
        assertEquals(0, status.droppedUnseen); assertEquals(3, status.droppedTotal)
    }

    @Test fun ledgerIsBounded() {
        val small = InboundOutbox(dao, { it() }, status, clock::now, cap = 5_000, ledgerCap = 4)
        (1..6).forEach { clock.ms += 1; small.record("dev", listOf(sms(it))); small.ack(listOf(sms(it).key)) }
        assertEquals(4, dao.ledger.size)
        assertNull(dao.ledger[sms(1).key])
        // entries whose content is still waiting are never pruned
        (7..12).forEach { clock.ms += 1; small.record("dev", listOf(sms(it))) }
        assertEquals((7..12).map { sms(it).key }.toSet(), dao.ledger.filterValues { it.status == "pending" }.keys)
    }

    // ---- main-screen summary ----

    @Test fun lastReceivedFollowsTheNewestLiveMessage() {
        assertNull(status.lastInbound())
        outbox.record("dev", listOf(sms(1)))
        assertEquals(LastInbound(clock.ms, InboundState.Pending), status.lastInbound())
        clock.ms += 5_000
        outbox.record("dev", listOf(sms(2)))
        outbox.ack(listOf(sms(1).key))
        assertEquals(InboundState.Pending, status.lastInbound()!!.state)       // the ack was for an older message
        outbox.ack(listOf(sms(2).key))
        assertEquals(LastInbound(clock.ms, InboundState.Uploaded), status.lastInbound())
    }

    @Test fun lastReceivedShowsNotUploadedWhenParkedOrDropped() {
        outbox.record("dev", listOf(sms(1)))
        outbox.park(listOf(sms(1).key), "bad_address")
        assertEquals(InboundState.NotUploaded, status.lastInbound()!!.state)
    }

    @Test fun statusClearForgetsEverything() {
        outbox.record("dev", listOf(sms(1)))
        status.addDropped(2); status.recordUpload(true, null)
        status.clear()
        assertNull(status.lastInbound()); assertEquals(0, status.droppedTotal); assertNull(status.lastUpload())
    }

    /** Task 51 M16: the plain state keeps an opaque row id for the main-screen line, never the content hash (the message key). */
    @Test fun theMainScreenLineStoresNoMessageKey() {
        val kv = MemoryKv(); val st = InboundStatusStore(kv, clock::now); val ob = testOutbox(FakeOutboxDao(), st, clock)
        ob.record("dev", listOf(sms(1), sms(2)))
        val values = kv.keys().mapNotNull { kv.get(it) }
        assertTrue(values.none { v -> v.contains(sms(1).key) || v.contains(sms(2).key) })
        ob.ack(listOf(sms(2).key))
        assertEquals(InboundState.Uploaded, st.lastInbound()!!.state)
    }

    @Test fun aFinishedLineNeverChangesAgain() {
        outbox.record("dev", listOf(sms(1)))
        outbox.park(listOf(sms(1).key), "bad_address")
        outbox.ack(listOf(sms(1).key))
        assertEquals(InboundState.NotUploaded, status.lastInbound()!!.state)
    }

    /** Task 51 M17: while the server's Retry-After runs, a new SMS does not enqueue an upload of its own (the delayed retry is queued). */
    @Test fun uploadsAreDeferredUntilTheServersRetryAfterHasPassed() {
        val enq = mutableListOf<String>()
        val trigger = InboundUploadTrigger(status, { enq += "up" }, clock::now)
        trigger.request(); assertEquals(1, enq.size)
        status.deferUploads(clock.ms + 60_000)
        trigger.request(); assertEquals(1, enq.size)
        clock.ms += 60_001
        trigger.request(); assertEquals(2, enq.size)
    }

    /** Task 51 M4: after content is deleted the database is checkpointed (secure_delete zeroes the pages; the checkpoint writes them back). */
    @Test fun contentDeletionIsFollowedByACheckpoint() {
        var n = 0
        val ob = InboundOutbox(dao, { it() }, status, clock::now, checkpoint = { n++ })
        ob.record("dev", listOf(sms(1), sms(2), sms(3))); assertEquals(0, n)
        ob.ack(listOf(sms(1).key)); assertEquals(1, n)
        ob.park(listOf(sms(2).key), "x"); assertEquals(2, n)
        ob.clear(); assertEquals(3, n)
    }
}
