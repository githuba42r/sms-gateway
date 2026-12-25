package com.a42r.smsgateway.mms

import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.sms.FakeApi
import com.a42r.smsgateway.sms.HistoryOutcome
import com.a42r.smsgateway.sms.HistoryRequest
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import com.a42r.smsgateway.data.MemoryKv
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
        assertEquals(1, scanner().scanLive()!!.added)                          // older than the look-back: found by its higher _id (M6)
    }

    @Test fun aMessageDownloadedHoursLateIsFoundByIdBehindTheDateWindow() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 10))
        scanner().scanLive(); assertEquals(1L, cursors.liveId())
        source.rows = source.rows + mmsRow(2, t0 / 1000 - 3 * 3600)           // original date kept, but a new, higher _id
        val r = scanner().scanLive()!!
        assertEquals(1, r.added); assertEquals(2L, cursors.liveId())
        assertEquals(0, scanner().scanLive()!!.added)
    }

    @Test fun theFirstScanSeedsTheIdWatermarkFromTheDateWindowAndNeverWalksOldRows() = runTest {
        source.rows = listOf(mmsRow(1, t0 / 1000 - 90 * 86400), mmsRow(2, t0 / 1000 - 30))
        assertEquals(1, scanner().scanLive()!!.added)
        assertEquals(0, source.idCalls); assertEquals(2L, cursors.liveId())
        val empty = FakeMmsSource(listOf(mmsRow(1, t0 / 1000 - 90 * 86400)))
        val c2 = MmsCursorStore(MemoryKv())
        MmsScanner(empty, env.store, c2, { paired }, { emptyList() }, api, { env.clock.now() }, kotlinx.coroutines.Dispatchers.Unconfined).scanLive()
        assertNull(c2.liveId()); assertEquals(0, empty.idCalls)
    }

    @Test fun aProviderWithoutTheIdQueryKeepsTheOldDateWindow() = runTest {
        source.idQuery = false
        source.rows = listOf(mmsRow(1, t0 / 1000 - 10)); scanner().scanLive()
        source.rows = source.rows + mmsRow(2, t0 / 1000 - 20 * 60) + mmsRow(3, t0 / 1000 - 3 * 3600)
        assertEquals(1, scanner().scanLive()!!.added)             // 2 is inside the look-back, 3 only a history run finds
        assertEquals(2L, cursors.liveId())
    }

    @Test fun oneLiveScanIsBoundedInPages() = runTest {
        source.rows = (1..60).map { mmsRow(it.toLong(), t0 / 1000 - 1000 + it) }
        val r = scanner(page = 1).scanLive()!!
        assertEquals(MmsScanner.MAX_LIVE_PAGES, r.added)
        assertEquals(60, run { scanner(page = 1).scanLive(); env.store.count() })   // the next scan continues
    }

    @Test fun aBoundedTextReadStopsAtTheCap() {
        val big = ByteArray(MmsText.MAX_BYTES * 3) { 'a'.code.toByte() }
        assertEquals(MmsText.MAX_BYTES, MmsText.readBounded(java.io.ByteArrayInputStream(big)).length)
        assertEquals("hi", MmsText.readBounded(java.io.ByteArrayInputStream("hi".toByteArray())))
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
