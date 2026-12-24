package com.a42r.smsgateway.db

import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Task 51 M6: the DAO against REAL SQLite (the JVM tests use FakeOutboxDao, which only mirrors the intended semantics).
 * In-memory database; run with `./gradlew connectedDebugAndroidTest` on a device or emulator.
 */
@RunWith(AndroidJUnit4::class)
class OutboxDaoTest {
    private lateinit var db: GatewayDb
    private lateinit var dao: OutboxDao

    @Before fun open() {
        db = Room.inMemoryDatabaseBuilder(InstrumentationRegistry.getInstrumentation().targetContext, GatewayDb::class.java)
            .addCallback(GatewayDb.callback).build()
        dao = db.outbox()
    }
    @After fun close() { db.close() }

    private fun row(k: String, dev: String = "dev", ts: Long = 1L, enq: Long = 1L) = OutboxEntity(k, dev, "in", "+61400000001", "body $k", 1, ts, enq)

    @Test fun insertOrIgnoreReturnsMinusOneForAKnownKeyAndARowIdOtherwise() {
        val a = dao.insertOutbox(row("a"))
        assertTrue(a > 0)
        assertEquals(-1L, dao.insertOutbox(row("a").copy(body = "other")))
        assertEquals("body a", dao.oldest("dev", 10).single().body)
        assertEquals(listOf(a), dao.rowIds(listOf("a", "missing")))
    }

    @Test fun oldestOrdersByTimeThenEnqueueThenKeyAndFiltersTheDevice() {
        dao.insertOutbox(row("c", ts = 2, enq = 1)); dao.insertOutbox(row("b", ts = 1, enq = 5)); dao.insertOutbox(row("a", ts = 1, enq = 5))
        dao.insertOutbox(row("z", dev = "other", ts = 0))
        assertEquals(listOf("a", "b", "c"), dao.oldest("dev", 10).map { it.key })
        assertEquals(listOf("z", "a"), dao.oldestKeys(2))               // cap eviction looks across device ids
        assertEquals(1, dao.deleteOtherDevices("dev")); assertEquals(3, dao.outboxCount())
    }

    @Test fun fiveHundredBindsInOneInClauseWork() {
        val keys = (1..500).map { "k%03d".format(it) }
        db.runInTransaction { keys.forEach { dao.insertOutbox(row(it)); dao.upsertLedger(LedgerEntity(it, 1, "in", "pending", 1)) } }
        assertEquals(500, dao.rowIds(keys).size)
        dao.setStatus(keys, "acked", 9); assertEquals(500, dao.ackedAmong(keys).size)
        dao.deleteOutbox(keys); assertEquals(0, dao.outboxCount())
    }

    @Test fun pruneLedgerDropsTheOldestFinishedEntriesAndNeverPendingOnes() {
        dao.upsertLedger(LedgerEntity("p", 1, "in", "pending", 1))
        dao.upsertLedger(LedgerEntity("old", 1, "in", "acked", 2))
        dao.upsertLedger(LedgerEntity("mid", 1, "in", "parked", 3))
        dao.upsertLedger(LedgerEntity("new", 1, "in", "dropped", 4))
        dao.pruneLedger(2)
        assertEquals(2, dao.ledgerCount()); assertNull(dao.ledger("old")); assertNull(dao.ledger("mid"))
        assertEquals("pending", dao.ledger("p")!!.status)
    }

    @Test fun secureDeleteIsOnForTheWritingConnection() {
        db.openHelper.writableDatabase.query("PRAGMA secure_delete").use { c -> assertTrue(c.moveToFirst()); assertEquals(1, c.getInt(0)) }
    }
}
