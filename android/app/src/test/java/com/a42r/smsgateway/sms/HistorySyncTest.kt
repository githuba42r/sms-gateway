package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.MessagesOutcome
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Keyset-paged reader over a fake SMS provider (inbox + sent only; MMS never exists here). */
class FakeSmsSource(val rows: MutableList<HistoryRow> = mutableListOf()) : SmsSource {
    var readable = true
    val pages = mutableListOf<Triple<Long, Long, Long>>()
    override fun canRead() = readable
    override fun page(sinceMs: Long, afterDateMs: Long, afterId: Long, limit: Int): List<HistoryRow> {
        pages += Triple(sinceMs, afterDateMs, afterId)
        return rows.filter { it.dateMs >= sinceMs && (it.dateMs > afterDateMs || (it.dateMs == afterDateMs && it.id > afterId)) }
            .sortedWith(compareBy({ it.dateMs }, { it.id })).take(limit)
    }
}

class HistorySyncTest {
    private val day = 86_400_000L
    private val clock = Clock(1_800_000_000_000L)
    private val dao = FakeOutboxDao()
    private val status = InboundStatusStore(MemoryKv(), clock::now)
    private val outbox = testOutbox(dao, status, clock)
    private val api = FakeApi()
    private val source = FakeSmsSource()
    private var paired: String? = "dev"
    private val sync = HistorySync(api, source, outbox, status, { paired }, clock::now, Dispatchers.Unconfined)

    private fun row(id: Long, daysAgo: Double, type: Int = 1, body: String? = "m$id", addr: String? = "+61400000001", sentMs: Long = 0, sub: Int? = 1) =
        HistoryRow(id, type, addr, body, clock.ms - (daysAgo * day).toLong(), sentMs, sub)
    private fun uploadedIds() = api.messages.calls.flatten().map { it.body }

    @Test fun daysBackFilterUploadsOnlyThatWindowOldestFirst() = runTest {
        source.rows += listOf(row(1, 40.0), row(2, 29.0), row(3, 1.0), row(4, 10.0))
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        assertEquals(listOf("m2", "m4", "m3"), uploadedIds())
        assertEquals(clock.ms - 30 * day, source.pages.first().first)
        val r = status.historyResult()!!
        assertEquals(3, r.uploaded); assertNull(r.error); assertFalse(r.cancelled)
        assertNull(status.historyProgress())
    }

    @Test fun allMeansEverything() = runTest {
        source.rows += listOf(row(1, 4000.0), row(2, 1.0))
        sync.run(HistoryRequest.DaysBack(0))
        assertEquals(listOf("m1", "m2"), uploadedIds()); assertEquals(0L, source.pages.first().first)
    }

    @Test fun pagesAreKeysetAndBatchesNeverExceedTheServerLimit() = runTest {
        // 250 rows, several with the same date: keyset (date, id) must neither skip nor repeat one.
        (1L..250L).forEach { source.rows += row(it, 5.0 - (it / 3) * 0.001) }
        sync.run(HistoryRequest.DaysBack(30))
        assertTrue(api.messages.calls.all { it.size <= 100 })
        assertEquals(250, uploadedIds().size); assertEquals(250, uploadedIds().toSet().size)
        assertEquals(4, source.pages.size)          // 100, 100, 50, then an empty page
    }

    @Test fun inboxUsesTheSmsTimestampSoKeysMatchLiveReceptionAndSentUsesTheDate() = runTest {
        val r1 = row(1, 1.0, sentMs = clock.ms - day - 7_000)
        val r2 = row(2, 1.0, type = 2, addr = "+61400000009")
        val r3 = row(3, 1.0, sentMs = 0)
        source.rows += listOf(r1, r2, r3)
        sync.run(HistoryRequest.DaysBack(30))
        val items = api.messages.calls.flatten()
        assertEquals(listOf(r1.dateSentMs, r2.dateMs, r3.dateMs), items.map { it.tsMs })
        assertEquals(listOf("in", "out", "in"), items.map { it.direction })
        assertEquals(InboundKey.of("in", "+61400000001", r1.dateSentMs, "m1", 1), items[0].deviceMsgId)
    }

    @Test fun alreadyUploadedLiveMessagesAreSkipped() = runTest {
        val r1 = row(1, 1.0, sentMs = clock.ms - day)
        source.rows += listOf(r1, row(2, 0.5))
        outbox.record("dev", listOf(InboundSms("in", "+61400000001", "m1", 1, r1.dateSentMs)))
        outbox.ack(listOf(InboundKey.of("in", "+61400000001", r1.dateSentMs, "m1", 1)))
        sync.run(HistoryRequest.DaysBack(30))
        assertEquals(listOf("m2"), uploadedIds())
        assertEquals(1, status.historyResult()!!.skipped)
    }

    @Test fun unusableRowsAreSkippedNotSent() = runTest {
        source.rows += listOf(row(1, 1.0, addr = null), row(2, 1.0, addr = " "), row(3, 1.0, body = "x".repeat(5001)), row(4, 1.0, body = null), row(5, 1.0, sub = -1))
        sync.run(HistoryRequest.DaysBack(30))
        val items = api.messages.calls.flatten()
        assertEquals(listOf("", "m5"), items.map { it.body }); assertEquals(null, items[1].simSubscriptionId)
        assertEquals(3, status.historyResult()!!.skipped)
    }

    @Test fun aRejectedItemIsDroppedAndThePageResent() = runTest {
        source.rows += listOf(row(1, 1.0), row(2, 1.0, type = 2, addr = "abc"), row(3, 1.0))
        api.messages.outcomes += MessagesOutcome.Invalid(1, "bad_address")
        sync.run(HistoryRequest.DaysBack(30))
        assertEquals(listOf(listOf("m1", "m2", "m3"), listOf("m1", "m3")), api.messages.calls.map { c -> c.map { it.body } })
        assertEquals(2, status.historyResult()!!.uploaded); assertEquals(1, status.historyResult()!!.skipped)
    }

    @Test fun tooLargeSplitsThePage() = runTest {
        source.rows += (1L..4L).map { row(it, 1.0) }
        api.messages.outcomes += MessagesOutcome.TooLarge
        sync.run(HistoryRequest.DaysBack(30))
        assertEquals(listOf(4, 2, 2), api.messages.calls.map { it.size }); assertEquals(4, status.historyResult()!!.uploaded)
    }

    @Test fun serverErrorSavesProgressAndTheRetryResumesWithoutRestarting() = runTest {
        source.rows += (1L..150L).map { row(it, 2.0 - it * 0.001) }
        api.messages.outcomes += MessagesOutcome.Ok(emptyList())                // page 1 stored
        api.messages.outcomes += MessagesOutcome.RetryLater(503)
        assertEquals(HistoryOutcome.Retry, sync.run(HistoryRequest.DaysBack(30)))
        val p = status.historyProgress()!!
        assertEquals(100, p.uploaded)
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        assertEquals(listOf(100, 50, 50), api.messages.calls.map { it.size })
        assertEquals(150, status.historyResult()!!.uploaded)
    }

    @Test fun aDifferentRequestStartsAfresh() = runTest {
        source.rows += (1L..150L).map { row(it, 2.0 - it * 0.001) }
        api.messages.outcomes += MessagesOutcome.Ok(emptyList()); api.messages.outcomes += MessagesOutcome.RetryLater(503)
        sync.run(HistoryRequest.DaysBack(30))
        sync.run(HistoryRequest.DaysBack(7))
        assertEquals(listOf(100, 50, 100, 50), api.messages.calls.map { it.size })
    }

    @Test fun rateLimitedSavesProgressAndWaits() = runTest {
        source.rows += listOf(row(1, 1.0))
        api.messages.outcomes += MessagesOutcome.RateLimited(90)
        assertEquals(HistoryOutcome.RetryAfter(90), sync.run(HistoryRequest.DaysBack(30)))
        assertNotNull(status.historyProgress())
    }

    @Test fun stoppedSavesProgressAndCancelForgetsIt() = runTest {
        source.rows += (1L..300L).map { row(it, 2.0 - it * 0.001) }
        var pages = 0
        api.messages.default = { pages++; MessagesOutcome.Ok(emptyList()) }
        assertEquals(HistoryOutcome.Stopped, sync.run(HistoryRequest.DaysBack(30)) { pages >= 1 })
        assertEquals(100, status.historyProgress()!!.uploaded)
        sync.cancel()
        assertNull(status.historyProgress())
        assertTrue(status.historyResult()!!.cancelled)
        assertEquals(100, status.historyResult()!!.uploaded)
    }

    @Test fun cancelDuringARunStopsItAtTheNextPage() = runTest {
        source.rows += (1L..300L).map { row(it, 2.0 - it * 0.001) }
        api.messages.default = { sync.cancel(); MessagesOutcome.Ok(emptyList()) }
        assertEquals(HistoryOutcome.Stopped, sync.run(HistoryRequest.DaysBack(30)))
        assertEquals(1, api.messages.calls.size); assertNull(status.historyProgress()); assertTrue(status.historyResult()!!.cancelled)
    }

    /** A complete "All" upload of this pairing, so that a later web Resync goes by the server's cursor. */
    private suspend fun completeFullUpload() {
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(0)))
        assertTrue(status.fullHistoryDone)
        api.messages.calls.clear(); source.pages.clear()
    }

    @Test fun serverCursorUploadsNewerThanTheCursorWithAnOverlap() = runTest {
        source.rows += listOf(row(1, 10.0), row(2, 3.5), row(3, 2.5), row(4, 1.0))
        completeFullUpload()
        api.messages.cursor = CursorOutcome.Ok(clock.ms - 3 * day)
        sync.run(HistoryRequest.ServerCursor)
        assertEquals(listOf("m2", "m3", "m4"), uploadedIds())         // 1 day of overlap: duplicates are harmless
        assertEquals(clock.ms - 4 * day, source.pages.first().first)
    }

    // Task 57: the web Resync used to start at the server's newest message (minus a day), or the last 30 days on an empty server,
    // so older texts already on the phone could never reach the server that way: one live text made the cursor "now".
    @Test fun theFirstResyncOfAPairingUploadsEverythingEvenWhenALiveTextSetTheCursor() = runTest {
        source.rows += listOf(row(1, 400.0), row(2, 40.0), row(3, 0.1))
        api.messages.cursor = CursorOutcome.Ok(clock.ms - day / 10)       // one live text already on the server
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.ServerCursor))
        assertEquals(listOf("m1", "m2", "m3"), uploadedIds())
        assertEquals(0L, source.pages.first().first)
        assertTrue(status.fullHistoryDone)
    }

    @Test fun serverWithNoMessagesForThisPhoneGetsEverything() = runTest {
        source.rows += listOf(row(1, 40.0), row(2, 3.0))
        completeFullUpload()
        api.messages.cursor = CursorOutcome.Ok(null)
        sync.run(HistoryRequest.ServerCursor)
        assertEquals(listOf("m1", "m2"), uploadedIds())
    }

    @Test fun afterAFullUploadTheNextResyncGoesByTheCursor() = runTest {
        source.rows += listOf(row(1, 400.0), row(2, 0.5))
        api.messages.cursor = CursorOutcome.Ok(clock.ms - day / 2)
        sync.run(HistoryRequest.ServerCursor)
        api.messages.calls.clear(); source.pages.clear()
        sync.run(HistoryRequest.ServerCursor)
        assertEquals(listOf("m2"), uploadedIds())
        assertEquals(clock.ms - day / 2 - day, source.pages.first().first)
    }

    @Test fun onlyAFinishedRunOverEverythingCountsAsAFullUpload() = runTest {
        source.rows += listOf(row(1, 400.0), row(2, 0.5))
        sync.run(HistoryRequest.DaysBack(90))
        assertFalse(status.fullHistoryDone)                               // a window is not everything
        api.messages.outcomes += MessagesOutcome.Rejected(403)
        sync.run(HistoryRequest.DaysBack(0))
        assertFalse(status.fullHistoryDone)                               // stopped with an error
        api.messages.default = { sync.cancel(); MessagesOutcome.Ok(emptyList()) }
        sync.run(HistoryRequest.DaysBack(0))
        assertFalse(status.fullHistoryDone)                               // cancelled
        api.messages.default = { MessagesOutcome.Ok(emptyList()) }
        sync.run(HistoryRequest.DaysBack(0))
        assertTrue(status.fullHistoryDone)
        status.clear()                                                    // unpair / re-pair / removed: the next Resync is full again
        assertFalse(status.fullHistoryDone)
    }

    @Test fun cursorFailures() = runTest {
        api.messages.cursor = CursorOutcome.RateLimited(60)
        assertEquals(HistoryOutcome.RetryAfter(60), sync.run(HistoryRequest.ServerCursor))
        api.messages.cursor = CursorOutcome.RetryLater(500)
        assertEquals(HistoryOutcome.Retry, sync.run(HistoryRequest.ServerCursor))
        api.messages.cursor = CursorOutcome.Rejected(404)
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.ServerCursor))
        assertEquals("http_404", status.historyResult()!!.error)
    }

    @Test fun withoutReadSmsNothingIsReadAndTheReasonIsShown() = runTest {
        source.readable = false; source.rows += row(1, 1.0)
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        assertTrue(source.pages.isEmpty()); assertEquals("no_permission", status.historyResult()!!.error)
    }

    @Test fun deviceRemovedEndsQuietlyAndUnpairedDoesNothing() = runTest {
        source.rows += row(1, 1.0)
        api.messages.outcomes += DeviceRemovedException()
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        paired = null
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        assertEquals(1, api.messages.calls.size)
    }

    @Test fun otherClientErrorEndsWithAVisibleError() = runTest {
        source.rows += row(1, 1.0)
        api.messages.outcomes += MessagesOutcome.Rejected(403)
        assertEquals(HistoryOutcome.Done, sync.run(HistoryRequest.DaysBack(30)))
        assertEquals("http_403", status.historyResult()!!.error); assertNull(status.historyProgress())
    }

    @Test fun requestWireFormatRoundTrips() {
        for (r in listOf(HistoryRequest.ServerCursor, HistoryRequest.DaysBack(0), HistoryRequest.DaysBack(7), HistoryRequest.DaysBack(90)))
            assertEquals(r, HistoryRequest.fromWire(r.wire))
        assertNull(HistoryRequest.fromWire("nonsense")); assertNull(HistoryRequest.fromWire(null))
        assertEquals(listOf(7, 30, 90, 0), HistoryRequest.DAYS_CHOICES); assertEquals(30, HistoryRequest.DEFAULT_DAYS)
    }
}
