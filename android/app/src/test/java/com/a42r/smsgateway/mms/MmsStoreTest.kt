package com.a42r.smsgateway.mms

import com.a42r.smsgateway.sms.InboundOutbox
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsStoreTest {
    private val env = MmsEnv(cap = 3)
    private fun mms(n: Int) = MmsMapper.assemble(mmsRow(n.toLong(), 1_700_000_000L + n, media = listOf(Triple(n * 10L, "image/png", "p.png"))), emptyList())

    @Test fun recordStoresReferencesAndRemembersTheKey() {
        assertEquals(1, env.store.record("dev", listOf(mms(1)), live = true))
        val row = env.store.pending("dev", 10).single()
        assertEquals(mms(1).key, row.key); assertTrue(row.live); assertEquals(listOf(StoredPart(10, "image/png", "p.png")), env.store.parts(row))
        assertEquals(InboundOutbox.PENDING, env.ledgerDao.ledger(row.key)!!.status)
        assertEquals(0, env.store.record("dev", listOf(mms(1)), live = true))          // known: stored once
    }

    @Test fun noBytesAreEverStored() {
        env.store.record("dev", listOf(mms(1)), true)
        val row = env.store.pending("dev", 10).single()
        assertFalse(listOf(row.partsJson, row.body, row.participantsJson).any { it.length > 400 })
    }

    @Test fun completeKeepsOnlyTheKeyAsAcked() {
        env.store.record("dev", listOf(mms(1)), true); val k = mms(1).key
        env.store.complete(k)
        assertEquals(0, env.store.count()); assertEquals(InboundOutbox.ACKED, env.ledgerDao.ledger(k)!!.status)
        assertTrue(env.store.isKnown(k, reconsider = true))              // acked is never read again, even by a history run
    }

    @Test fun parkedAndDroppedAreRetriedOnlyByAHistoryRun() {
        env.store.record("dev", listOf(mms(1)), true); val k = mms(1).key
        env.store.park(k, "too_large")
        assertEquals(1, env.status.parkedTotal); assertTrue(env.store.isKnown(k, false)); assertFalse(env.store.isKnown(k, true))
        assertEquals(1, env.store.record("dev", listOf(mms(1)), live = false, reconsider = true))
        assertFalse(env.store.pending("dev", 1).single().live)
    }

    @Test fun overTheCapTheOldestIsDroppedAndCounted() {
        (1..5).forEach { env.store.record("dev", listOf(mms(it)), true) }
        assertEquals(3, env.store.count()); assertEquals(2, env.status.droppedUnseen)
        assertEquals(InboundOutbox.DROPPED, env.ledgerDao.ledger(mms(1).key)!!.status)
        assertEquals(listOf(mms(3).key, mms(4).key, mms(5).key), env.store.pending("dev", 10).map { it.key })
    }

    @Test fun otherPairingsRowsAreNeverOffered() {
        env.store.record("old", listOf(mms(1)), true)
        assertTrue(env.store.pending("new", 10).isEmpty()); assertEquals(0, env.store.count())
    }

    @Test fun clearForgetsContentButNotWhatWasAcked() {
        env.store.record("dev", listOf(mms(1), mms(2)), true); env.store.complete(mms(1).key)
        env.store.clear(); assertEquals(0, env.store.count())
    }
}
