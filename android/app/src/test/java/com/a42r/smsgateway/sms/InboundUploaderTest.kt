package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InboundUploaderTest {
    private val dao = FakeOutboxDao()
    private val status = InboundStatusStore(MemoryKv())
    private val clock = Clock()
    private val outbox = testOutbox(dao, status, clock)
    private val api = FakeApi()
    private var paired: String? = "dev"
    private val up = InboundUploader(api, outbox, status, { paired }, clock::now, Dispatchers.Unconfined)
    private fun keys() = outbox.pending("dev", 10_000).map { it.key }

    @Test fun uploadsOldestFirstInBatchesOfAtMost100AndDeletesWhatWasAcked() = runTest {
        outbox.record("dev", (1..250).reversed().map { sms(it) })
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(listOf(100, 100, 50), api.messages.calls.map { it.size })
        assertEquals((1..250).map { sms(it).key }, api.messages.calls.flatten().map { it.deviceMsgId })
        assertTrue(keys().isEmpty())
        assertTrue(status.lastUpload()!!.ok)
    }

    @Test fun itemsCarryTheDocumentedFields() = runTest {
        outbox.record("dev", listOf(sms(1, body = "hi", addr = "Telstra", sub = 2)))
        up.run()
        val i = api.messages.calls.single().single()
        assertEquals(listOf(sms(1, body = "hi", addr = "Telstra", sub = 2).key, "in", "Telstra", "hi", 2, sms(1).tsMs),
            listOf(i.deviceMsgId, i.direction, i.address, i.body, i.simSubscriptionId, i.tsMs))
    }

    @Test fun onlyAckedIdsAreDeletedAndNoProgressStopsTheRun() = runTest {
        outbox.record("dev", listOf(sms(1), sms(2)))
        api.messages.outcomes += MessagesOutcome.Ok(listOf(sms(2).key))
        api.messages.outcomes += MessagesOutcome.Ok(emptyList())
        assertEquals(UploadOutcome.Retry, up.run())
        assertEquals(listOf(sms(1).key), keys())
        assertEquals(2, api.messages.calls.size)
    }

    @Test fun duplicateIsSuccess() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += MessagesOutcome.Duplicate
        assertEquals(UploadOutcome.Done, up.run()); assertTrue(keys().isEmpty())
        assertEquals("acked", dao.ledger[sms(1).key]!!.status)
    }

    @Test fun unprocessableItemIsParkedVisiblyAndTheRestStillGoes() = runTest {
        outbox.record("dev", listOf(sms(1), sms(2), sms(3)))
        api.messages.outcomes += MessagesOutcome.Invalid(1, "bad_address")
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(listOf(listOf(1, 2, 3), listOf(1, 3)).map { l -> l.map { sms(it).key } }, api.messages.calls.map { c -> c.map { it.deviceMsgId } })
        assertEquals("parked", dao.ledger[sms(2).key]!!.status); assertEquals(1, status.parkedTotal)
        assertTrue(keys().isEmpty())
    }

    @Test fun unprocessableWithoutAnIndexParksTheWholeBatchNotAHotLoop() = runTest {
        outbox.record("dev", listOf(sms(1), sms(2)))
        api.messages.outcomes += MessagesOutcome.Invalid(null, "too_many_messages")
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(1, api.messages.calls.size); assertEquals(2, status.parkedTotal)
    }

    @Test fun oversizedItemsAreParkedBeforeSending() = runTest {
        outbox.record("dev", listOf(sms(1, body = "x".repeat(5001)), sms(2), sms(3, addr = "x".repeat(65)), sms(4, addr = " ")))
        up.run()
        assertEquals(listOf(sms(2).key), api.messages.calls.single().map { it.deviceMsgId })
        assertEquals(3, status.parkedTotal)
    }

    @Test fun fiveThousandCharBodyIsStillSent() = runTest {
        outbox.record("dev", listOf(sms(1, body = "x".repeat(5000))))
        up.run(); assertEquals(1, api.messages.calls.size); assertEquals(0, status.parkedTotal)
    }

    @Test fun tooLargeHalvesTheBatchThenParksASingleItem() = runTest {
        outbox.record("dev", (1..4).map { sms(it) })
        api.messages.outcomes += MessagesOutcome.TooLarge          // 4 -> 2
        api.messages.outcomes += MessagesOutcome.TooLarge          // 2 -> 1
        api.messages.outcomes += MessagesOutcome.TooLarge          // 1 item too large: parked
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(listOf(4, 2, 1, 1, 1, 1), api.messages.calls.map { it.size })
        assertEquals(1, status.parkedTotal); assertTrue(keys().isEmpty())
    }

    @Test fun rateLimitedHonoursRetryAfterWithinBounds() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += MessagesOutcome.RateLimited(42)
        assertEquals(UploadOutcome.RetryAfter(42), up.run())
        api.messages.outcomes += MessagesOutcome.RateLimited(null)
        assertEquals(UploadOutcome.RetryAfter(InboundUploader.DEFAULT_RETRY_AFTER_S), up.run())
        api.messages.outcomes += MessagesOutcome.RateLimited(1)
        assertEquals(UploadOutcome.RetryAfter(InboundUploader.MIN_RETRY_AFTER_S), up.run())
        api.messages.outcomes += MessagesOutcome.RateLimited(999_999)
        assertEquals(UploadOutcome.RetryAfter(InboundUploader.MAX_RETRY_AFTER_S), up.run())
        assertEquals(listOf(sms(1).key), keys())
        assertEquals("rate_limited", status.lastUpload()!!.error)
    }

    @Test fun serverErrorsAndNetworkRetryWithBackoffKeepingEverything() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += MessagesOutcome.RetryLater(503)
        assertEquals(UploadOutcome.Retry, up.run())
        api.messages.outcomes += MessagesOutcome.RetryLater(null)
        assertEquals(UploadOutcome.Retry, up.run())
        assertEquals(listOf(sms(1).key), keys()); assertEquals("network", status.lastUpload()!!.error)
        // the idempotent resend: same id, same content
        up.run()
        assertEquals(1, api.messages.calls.map { it.single().deviceMsgId }.distinct().size)
        assertTrue(keys().isEmpty())
    }

    @Test fun otherClientErrorsStopWithAVisibleStatusAndKeepTheMessages() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += MessagesOutcome.Rejected(404)
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(1, api.messages.calls.size)
        assertEquals(listOf(sms(1).key), keys()); assertEquals("http_404", status.lastUpload()!!.error)
    }

    @Test fun deviceRemovedEndsQuietly() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += DeviceRemovedException()
        assertEquals(UploadOutcome.Done, up.run())
    }

    @Test fun genericUnauthorizedRetriesLaterAndKeepsEverything() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += PairingInvalidException()
        assertEquals(UploadOutcome.Retry, up.run())
        assertEquals(listOf(sms(1).key), keys()); assertEquals("unauthorized", status.lastUpload()!!.error)
    }

    @Test fun notPairedOrNothingPendingDoesNothing() = runTest {
        assertEquals(UploadOutcome.Done, up.run()); assertTrue(api.messages.calls.isEmpty())
        outbox.record("dev", listOf(sms(1)))
        paired = null
        assertEquals(UploadOutcome.Done, up.run()); assertTrue(api.messages.calls.isEmpty())
    }

    @Test fun aNewPairingNeverReceivesTheOldPairingsMessages() = runTest {
        outbox.record("dev", listOf(sms(1)))
        paired = "new"
        up.run()
        assertTrue(api.messages.calls.isEmpty()); assertTrue(dao.outbox.isEmpty())
    }

    /** Task 51 M1: a 409 without the explicit duplicate code is not proof the server has the messages: they stay. */
    @Test fun aPlain409KeepsTheBatch() = runTest {
        outbox.record("dev", listOf(sms(1), sms(2)))
        api.messages.outcomes += MessagesOutcome.Rejected(409)
        assertEquals(UploadOutcome.Done, up.run())
        assertEquals(listOf(sms(1).key, sms(2).key), keys()); assertEquals("pending", dao.ledger[sms(1).key]!!.status)
        assertEquals("http_409", status.lastUpload()!!.error)
    }

    /** Task 51 M17: a 429 remembers until when uploads wait; a later successful run forgets it. */
    @Test fun rateLimitedRemembersRetryUntilAndSuccessClearsIt() = runTest {
        outbox.record("dev", listOf(sms(1)))
        api.messages.outcomes += MessagesOutcome.RateLimited(120)
        up.run()
        assertTrue(status.uploadDeferred(clock.ms + 119_000)); assertFalse(status.uploadDeferred(clock.ms + 121_000))
        up.run()
        assertFalse(status.uploadDeferred(clock.ms))
    }
}
