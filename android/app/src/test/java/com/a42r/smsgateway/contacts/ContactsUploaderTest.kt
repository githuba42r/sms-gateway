package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.ContactsPageOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FakeContactsReader(var contacts: List<Contact> = emptyList(), var allowed: Boolean = true) : ContactsReader {
    var opens = 0; var failWith: Throwable? = null
    override fun canRead() = allowed
    override fun open(): ContactStream {
        opens++; failWith?.let { throw it }
        val it = contacts.iterator()
        return object : ContactStream { override fun hasNext() = it.hasNext(); override fun next() = it.next(); override fun close() {} }
    }
}

class Sent(val syncId: String, val seq: Int, val final: Boolean, val contacts: List<Contact>)

class FakeContactsApi : com.a42r.smsgateway.net.GatewayApi by com.a42r.smsgateway.sms.FakeApi() {
    val sent = mutableListOf<Sent>()
    val script = ArrayDeque<Any>()          // ContactsPageOutcome | Throwable; empty = Ok
    override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<Contact>): ContactsPageOutcome {
        sent += Sent(syncId, seq, final, contacts)
        val n = if (script.isEmpty()) ContactsPageOutcome.Ok else script.removeFirst()
        if (n is Throwable) throw n
        return n as ContactsPageOutcome
    }
}

fun people(n: Int, numbersEach: Int = 1, pad: Int = 0) = (1..n).map { Contact("id$it", "N".repeat(1 + pad) + it, (1..numbersEach).map { k -> ContactNumber("0400%06d".format(it * 100 + k), "mobile") }) }

class ContactsUploaderTest {
    private val api = FakeContactsApi()
    private val reader = FakeContactsReader()
    private val store = ContactsSyncStore(memKv())
    private var ids = 0
    private var lost = 0
    private val pauses = mutableListOf<Long>()
    private fun up(now: Long = 5_000L) = ContactsUploader(api, reader, store, now = { now }, newSyncId = { "sync-${++ids}-aaaaaaaaaaaaaaaa" },
        io = Dispatchers.Unconfined, pause = { pauses += it }, onPermissionLost = { lost++ })

    @Test fun emptyAddressBookIsOneEmptyFinalPage() = runTest {
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        val s = api.sent.single(); assertEquals(0, s.seq); assertTrue(s.final); assertEquals(emptyList<Contact>(), s.contacts)
        assertEquals(ContactsSyncResult(5_000L, 0, true, false, null), store.lastResult())
    }

    @Test fun pagesOf500WithSeqAndFinalOnlyOnTheLast() = runTest {
        reader.contacts = people(1200); up().run(0)
        assertEquals(listOf(500, 500, 200), api.sent.map { it.contacts.size }); assertEquals(listOf(0, 1, 2), api.sent.map { it.seq })
        assertEquals(listOf(false, false, true), api.sent.map { it.final }); assertEquals(1, api.sent.map { it.syncId }.toSet().size)
        assertEquals(1200, store.lastResult()!!.count)
        assertEquals((1..1200).map { "id$it" }, api.sent.flatMap { p -> p.contacts.map { it.id } })
    }

    @Test fun exactly500IsASingleFinalPage() = runTest {
        reader.contacts = people(500); up().run(0)
        assertEquals(1, api.sent.size); assertTrue(api.sent[0].final)
    }

    @Test fun syncIdIsFreshPerSnapshotAndLongEnough() = runTest {
        reader.contacts = people(3); up().run(0); up().run(0)
        assertNotEquals(api.sent[0].syncId, api.sent[1].syncId)
    }

    @Test fun pagesAreSplitToStayUnder1MB() = runTest {
        // ~9 KB per contact: 20 numbers of 40 chars + labels
        val big = (1..800).map { Contact("id$it", "n$it", (1..20).map { k -> ContactNumber("%040d".format(it * 100L + k), "l".repeat(40)) }) }
        reader.contacts = big; up().run(0)
        assertTrue("pages ${api.sent.size}", api.sent.size >= 2)
        api.sent.forEach { assertTrue(ContactsJson.page(it.syncId, it.seq, it.final, it.contacts).size <= 1_000_000) ; assertTrue(it.contacts.size <= 500) }
        assertEquals(800, api.sent.sumOf { it.contacts.size }); assertEquals(listOf(true), api.sent.map { it.final }.takeLast(1))
        assertEquals(1, api.sent.count { it.final })
    }

    @Test fun capsAt20000AndRecordsTruncated() = runTest {
        reader.contacts = people(20_050); up().run(0)
        assertEquals(20_000, api.sent.sumOf { it.contacts.size }); assertEquals(40, api.sent.size); assertTrue(api.sent.last().final)
        val r = store.lastResult()!!; assertTrue(r.ok); assertTrue(r.truncated); assertEquals(20_000, r.count)
        assertEquals("id20000", api.sent.last().contacts.last().id)
    }

    @Test fun exactly20000IsNotTruncated() = runTest {
        reader.contacts = people(20_000); up().run(0); assertFalse(store.lastResult()!!.truncated)
    }

    @Test fun serverErrorRetriesThePageThreeTimesWithTheSameBodyThenAsksWorkManagerToRetry() = runTest {
        reader.contacts = people(3)
        repeat(3) { api.script += ContactsPageOutcome.RetryLater(503) }
        assertEquals(ContactsRunOutcome.Retry, up().run(0))
        assertEquals(3, api.sent.size); assertEquals(1, api.sent.map { it.syncId }.toSet().size)
        assertTrue(api.sent.all { it.seq == 0 && it.final && it.contacts == api.sent[0].contacts })
        assertEquals(2, pauses.size); assertNull(store.lastResult())            // not final yet: nothing recorded
    }

    @Test fun aTransientFailureOnPageTwoResendsPageTwoOnlyAndSucceeds() = runTest {
        reader.contacts = people(700)
        api.script += ContactsPageOutcome.Ok; api.script += ContactsPageOutcome.RetryLater(null)
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(listOf(0, 1, 1), api.sent.map { it.seq }); assertTrue(store.lastResult()!!.ok)
        assertEquals(api.sent[1].contacts, api.sent[2].contacts)
    }

    @Test fun lastAttemptRecordsTheError() = runTest {
        reader.contacts = people(3); repeat(3) { api.script += ContactsPageOutcome.RetryLater(503) }
        assertEquals(ContactsRunOutcome.Done, up().run(ContactsUploader.MAX_ATTEMPTS - 1))
        val r = store.lastResult()!!; assertFalse(r.ok); assertEquals("server_503", r.error)
        api.script += ContactsPageOutcome.RetryLater(null); repeat(2) { api.script += ContactsPageOutcome.RetryLater(null) }
        up().run(ContactsUploader.MAX_ATTEMPTS - 1); assertEquals("network", store.lastResult()!!.error)
    }

    @Test fun networkExceptionCountsAsTransient() = runTest {
        reader.contacts = people(3); repeat(3) { api.script += GatewayIoException("io") }
        assertEquals(ContactsRunOutcome.Retry, up().run(0))
    }

    @Test fun rateLimitHonoursRetryAfterWithinBounds() = runTest {
        reader.contacts = people(3)
        api.script += ContactsPageOutcome.RateLimited(1200); assertEquals(ContactsRunOutcome.RetryAfter(1200), up().run(0))
        assertEquals("rate_limited", store.lastResult()!!.error); assertEquals(1, api.sent.size)
        api.script += ContactsPageOutcome.RateLimited(null); assertEquals(ContactsRunOutcome.RetryAfter(ContactsUploader.DEFAULT_RETRY_AFTER_S), up().run(0))
        api.script += ContactsPageOutcome.RateLimited(1); assertEquals(ContactsRunOutcome.RetryAfter(ContactsUploader.MIN_RETRY_AFTER_S), up().run(0))
        api.script += ContactsPageOutcome.RateLimited(999_999); assertEquals(ContactsRunOutcome.RetryAfter(ContactsUploader.MAX_RETRY_AFTER_S), up().run(0))
    }

    @Test fun supersededRestartsOnceWithAFreshSyncIdFromSeqZero() = runTest {
        reader.contacts = people(700)
        api.script += ContactsPageOutcome.Ok; api.script += ContactsPageOutcome.Superseded
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(listOf(0, 1, 0, 1), api.sent.map { it.seq }); assertNotEquals(api.sent[0].syncId, api.sent[2].syncId)
        assertEquals(api.sent[2].syncId, api.sent[3].syncId); assertTrue(store.lastResult()!!.ok); assertEquals(2, reader.opens)
    }

    @Test fun aSecondSupersededGivesUp() = runTest {
        reader.contacts = people(3); api.script += ContactsPageOutcome.Superseded; api.script += ContactsPageOutcome.Superseded
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(2, api.sent.size); assertEquals("superseded", store.lastResult()!!.error)
    }

    @Test fun unprocessableAbortsWithoutRetryAndRecordsTheStatus() = runTest {
        reader.contacts = people(700); api.script += ContactsPageOutcome.Rejected(422)
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(1, api.sent.size); assertEquals(ContactsSyncResult(5_000L, 0, false, false, "http_422"), store.lastResult())
    }

    @Test fun unauthorizedRecordsAndStops() = runTest {
        reader.contacts = people(3); api.script += PairingInvalidException()
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertEquals("unauthorized", store.lastResult()!!.error)
    }

    @Test fun deviceGoneRecordsNothingBecauseTheStateWasWiped() = runTest {
        reader.contacts = people(3); api.script += DeviceRemovedException()
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertNull(store.lastResult())
    }

    @Test fun notPairedIsQuietlyDone() = runTest {
        reader.contacts = people(3); api.script += NotPairedException()
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertNull(store.lastResult())
    }

    @Test fun withoutPermissionNothingIsReadOrSent() = runTest {
        reader.allowed = false; reader.contacts = people(3)
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(0, api.sent.size); assertEquals(0, reader.opens); assertEquals(1, lost)
    }

    @Test fun permissionRevokedMidReadStopsAsNotAllowed() = runTest {
        reader.failWith = SecurityException("revoked")
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertEquals(1, lost); assertEquals(0, api.sent.size)
    }

    @Test fun otherReadFailureIsRecordedWithoutDetails() = runTest {
        reader.failWith = IllegalStateException("secret name Ann")
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertEquals("read_failed", store.lastResult()!!.error)
    }

    @Test fun concurrentRunsAreSerialised() = runTest {
        reader.contacts = people(3)
        val u = up()
        val a = async { u.run(0) }; val b = async { u.run(0) }
        a.await(); b.await(); assertEquals(2, api.sent.size)
    }

    // ---- Task 51 M8: an unchanged address book is not re-uploaded by the observer ----

    @Test fun observerRunSkipsAnUnchangedSnapshotButUploadsAChangedOne() = runTest {
        reader.contacts = people(3)
        assertEquals(ContactsRunOutcome.Done, up().run(0)); assertEquals(1, api.sent.size)
        assertEquals(ContactsRunOutcome.Done, up().run(0, onlyIfChanged = true)); assertEquals("unchanged: nothing sent", 1, api.sent.size)
        reader.contacts = people(3).mapIndexed { i, c -> if (i == 1) c.copy(name = "Renamed") else c }
        up().run(0, onlyIfChanged = true); assertEquals(2, api.sent.size)
        up().run(0, onlyIfChanged = true); assertEquals(2, api.sent.size)
    }

    @Test fun theDailyRunAndTheButtonAlwaysUpload() = runTest {
        reader.contacts = people(3)
        up().run(0); up().run(0); assertEquals(2, api.sent.size)
    }

    @Test fun aFailedUploadIsNotRememberedAsTheServersSnapshot() = runTest {
        reader.contacts = people(3)
        api.script += ContactsPageOutcome.Rejected(422)
        up().run(0); assertEquals(1, api.sent.size)
        up().run(0, onlyIfChanged = true); assertEquals("not skipped: the server never got it", 2, api.sent.size)
    }

    @Test fun theSnapshotHashIsForgottenWithTheSyncState() = runTest {
        reader.contacts = people(3); up().run(0)
        assertTrue(store.snapshotHash != null); store.clear(); assertNull(store.snapshotHash)
    }

    /** Task 51 M2: a 409 conflict (a concurrent upload) is retried in place, not recorded as a permanent refusal. */
    @Test fun aConflictIsRetriedInPlace() = runTest {
        reader.contacts = people(3)
        api.script += ContactsPageOutcome.RetryLater(409)
        assertEquals(ContactsRunOutcome.Done, up().run(0))
        assertEquals(2, api.sent.size); assertTrue(store.lastResult()!!.ok)
    }
}
