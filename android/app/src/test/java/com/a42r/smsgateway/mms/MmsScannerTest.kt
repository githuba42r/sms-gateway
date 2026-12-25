package com.a42r.smsgateway.mms

import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.sms.FakeApi
import com.a42r.smsgateway.sms.HistoryOutcome
import com.a42r.smsgateway.sms.HistoryRequest
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MmsScannerTest {
    private val env = MmsEnv()
    private val source = FakeMmsSource()
    private val cursors = MmsCursorStore(env.kv)
    private val api = FakeApi()
    private var paired: String? = "dev"
    private val t0 = 1_700_000_000_000L
    private fun scanner(page: Int = 50, high: Int = 500) =
        MmsScanner(source, env.store, cursors, { paired }, { listOf("+61499999999") }, api, { env.clock.now() }, kotlinx.coroutines.Dispatchers.Unconfined, page, high)
    init { env.clock.ms = t0 }

    @Test fun firstScanLooksBackAnHourAndStoresNewMessages() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 600), mmsRow(2, t0 / 1000 - 7200))
        val r = scanner().scanLive()!!
        assertEquals(1, r.added); assertEquals(1, env.store.count())
        assertEquals(t0 - 600_000, cursors.liveDateMs())
    }

    @Test fun aKnownMessageIsNeverReadAgain() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 10))
        scanner().scanLive(); source.loaded.clear()
        assertEquals(0, scanner().scanLive()!!.added); assertTrue("no part or address query for a known key", source.loaded.isEmpty())
    }

    @Test fun aMessageTheDefaultAppFinishedLateIsFoundBehindTheCursor() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 10))
        scanner().scanLive()
        source.rows = source.rows + mmsRow(2, t0 / 1000 - 20 * 60)           // downloaded now, dated 20 minutes ago
        assertEquals(1, scanner().scanLive()!!.added)
        source.rows = source.rows + mmsRow(3, t0 / 1000 - 3 * 3600)
        assertEquals(0, scanner().scanLive()!!.added)                          // older than the look-back: only a history run finds it
    }

    @Test fun pagesAreWalkedUntilEmpty() = runTest {
        source.rows = (1..7).map { mmsRow(it.toLong(), t0 / 1000 - 100 + it) }
        assertEquals(7, scanner(page = 3).scanLive()!!.added)
    }

    @Test fun reportsNotificationsStillWaitingForTheirDownload() = runTest {
        source.waiting = 2
        assertEquals(2, scanner().scanLive()!!.waiting)
    }

    @Test fun nothingHappensUnpairedOrWithoutReadSms() = runTest {
        paired = null; assertNull(scanner().scanLive()); assertEquals(0, source.headCalls)
        paired = "dev"; source.readable = false; assertNull(scanner().scanLive())
        assertEquals(HistoryOutcome.Done, scanner().scanHistory(HistoryRequest.DaysBack(7)))
        assertEquals(0, env.store.count())
    }

    @Test fun ownNumbersAreRemovedFromGroups() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 5, to = listOf("0499999999", "+61411111111")))
        scanner().scanLive()
        assertEquals(listOf("+61411111111"), env.store.participants(env.store.pending("dev", 1).single()))
    }

    // ---- history ----
    @Test fun historyByDaysStoresOlderMessagesAsNotLive() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 3 * 86400), mmsRow(2, t0 / 1000 - 40 * 86400))
        assertEquals(HistoryOutcome.Done, scanner().scanHistory(HistoryRequest.DaysBack(30)))
        val row = env.store.pending("dev", 10).single(); assertTrue(!row.live); assertNull(cursors.progress())
    }

    @Test fun historyFromTheServerCursorGoesAtLeastAWeekBack() = runTest {
        api.messages.cursor = CursorOutcome.Ok(t0 - 1000)
        source.rows = listOf(mmsRow(1, t0 / 1000 - 5 * 86400), mmsRow(2, t0 / 1000 - 6 * 86400), mmsRow(3, t0 / 1000 - 8 * 86400))
        assertEquals(HistoryOutcome.Done, scanner().scanHistory(HistoryRequest.ServerCursor))
        assertEquals(2, env.store.count())          // a week back at least, not the 8 day old one
        api.messages.cursor = CursorOutcome.RetryLater(503); cursors.finishHistory()
        assertEquals(HistoryOutcome.Retry, scanner().scanHistory(HistoryRequest.ServerCursor))
        api.messages.cursor = CursorOutcome.RateLimited(5); assertTrue(scanner().scanHistory(HistoryRequest.ServerCursor) is HistoryOutcome.RetryAfter)
    }

    @Test fun historyIsPacedByTheHighWaterMarkAndResumes() = runTest {
        source.rows = (1..10).map { mmsRow(it.toLong(), t0 / 1000 - 1000 + it) }
        var drains = 0
        val s = scanner(page = 2, high = 4)
        // The drain cannot make room: the run ends with Retry and its position is saved.
        assertEquals(HistoryOutcome.Retry, s.scanHistory(HistoryRequest.DaysBack(7)) { drains++ })
        assertEquals(1, drains); assertEquals(4, env.store.count()); assertTrue(cursors.progress()!!.afterId > 0)
        // After the queue drained the run goes on from where it was, not from the start.
        env.store.pending("dev", 100).forEach { env.store.complete(it.key) }
        source.loaded.clear()
        assertEquals(HistoryOutcome.Retry, s.scanHistory(HistoryRequest.DaysBack(7)) { })
        assertTrue("rows before the saved position are not read again", source.loaded.none { it <= 4 })
        env.store.pending("dev", 100).forEach { env.store.complete(it.key) }
        val done = s.scanHistory(HistoryRequest.DaysBack(7)) { env.store.pending("dev", 100).forEach { env.store.complete(it.key) } }
        assertEquals(HistoryOutcome.Done, done); assertNull(cursors.progress())
    }

    @Test fun aStoppedHistoryRunKeepsItsProgress() = runTest {
        source.rows = (1..6).map { mmsRow(it.toLong(), t0 / 1000 - 100 + it) }
        var stop = false
        val r = scanner(page = 2).scanHistory(HistoryRequest.DaysBack(7), { stop.also { stop = true } }) { }
        assertEquals(HistoryOutcome.Stopped, r); assertTrue(cursors.progress() != null)
    }
}
