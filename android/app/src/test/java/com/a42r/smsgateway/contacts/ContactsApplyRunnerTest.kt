package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.contacts.ContactChangeResult.State
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.ContactChangesOutcome
import com.a42r.smsgateway.net.ContactResultsOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 59: the apply loop (fetch, apply, answer, converge) with a fake server and a fake address book. */
class ContactsApplyRunnerTest {
    private val api = ApplyApi()
    private val book = FakeBook()
    private val kv = MemoryKv()
    private var t = 1_000_000L
    private val store = ContactsApplyStore(kv) { t }
    private var afterApply = 0
    private val runner = ContactsApplyRunner(api, book, store, afterApply = { afterApply++ }, io = Dispatchers.Unconfined)

    private fun add(id: String, cid: String = "cid-$id") = ContactChange(id, ChangeOp.Add, null, cid, "Neil", listOf(ContactNumber("+61412345678", "mobile")), "n")
    private fun upd(id: String, key: String = "k1") = ContactChange(id, ChangeOp.Update, key, null, "Anna", listOf(ContactNumber("+61412345671", "work")), "")
    private fun del(id: String, key: String = "k2") = ContactChange(id, ChangeOp.Delete, key, null, "", emptyList(), "")
    private fun page(vararg c: ContactChange, next: String? = null) = ContactChangesOutcome.Ok(ContactChangesPage(c.toList(), next))
    private fun posted() = api.posted.flatten()

    @Test fun theSharedVectorIsAppliedAndAnsweredAsTheProtocolSays() = runTest {
        book.contacts["lookup-key-17"] = contactHandle(1, 10L to DataKinds.NAME)
        book.contacts["lookup-key-23"] = contactHandle(2)
        book.nextKey = "lookup-key-90"
        api.fetches += ContactChangesOutcome.Ok(ContactChangesJson.parse(applyVectors()["changes_response"].toString())!!)
        assertEquals(ApplyOutcome.Done, runner.run(0))
        assertEquals(listOf(
            ContactChangeResult.applied("5d1f0c7e9a3b4c2d8e6f1a0b9c8d7e6f", "lookup-key-90"),
            ContactChangeResult.applied("6e2a1d8f0b4c5d3e9f7a2b1c0d9e8f70"),
            ContactChangeResult.applied("7f3b2e9a1c5d6e4f0a8b3c2d1e0f9a81"),
        ), posted())
        assertEquals(1, afterApply)
        assertTrue(book.contacts.containsKey("lookup-key-17")); assertTrue(!book.contacts.containsKey("lookup-key-23"))
    }

    @Test fun withoutPermissionEveryChangeIsRejectedNoPermissionAndTheBookIsUntouched() = runTest {
        book.edit = false
        book.contacts["k1"] = contactHandle(1)
        api.fetches += page(add("a"), upd("b"), del("c"))
        assertEquals(ApplyOutcome.Done, runner.run(0))
        assertEquals(listOf("a", "b", "c").map { ContactChangeResult.rejected(it, "no_permission") }, posted())
        assertTrue(book.batches.isEmpty()); assertEquals(0, store.ledgerSize()); assertEquals(0, afterApply)
        assertEquals(ContactsApplyStatus(0, null, t, null), store.status())
    }

    @Test fun aSecurityExceptionFromTheProviderIsNoPermission() = runTest {
        book.throwOnExecute = SecurityException(); book.contacts["k1"] = contactHandle(1)
        api.fetches += page(upd("b"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.rejected("b", "no_permission")), posted())
    }

    @Test fun updateOfAMissingContactIsFailedNotFound_deleteOfAMissingOneIsApplied() = runTest {
        api.fetches += page(upd("u", "gone"), del("d", "gone"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.failed("u", "not_found"), ContactChangeResult.applied("d")), posted())
        assertTrue(book.batches.isEmpty())
    }

    @Test fun malformedChangesAreFailedBadChange_unknownOpIsRejected() = runTest {
        api.fetches += page(ContactChange("a", ChangeOp.Add, null, null, "x", emptyList(), ""), ContactChange("b", ChangeOp.Update, null, null, "x", emptyList(), ""),
            ContactChange("c", ChangeOp.Unknown, null, null, "", emptyList(), ""))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.failed("a", "bad_change"), ContactChangeResult.failed("b", "bad_change"), ContactChangeResult.rejected("c", "unsupported_op")), posted())
    }

    @Test fun aProviderFailureIsFailedError() = runTest {
        book.throwOnExecute = IllegalStateException("x"); book.contacts["k1"] = contactHandle(1)
        api.fetches += page(upd("b"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.failed("b", "error")), posted())
        assertEquals(0, afterApply)
    }

    // ---- idempotence ----

    @Test fun aCrashAfterTheBatchButBeforeTheLedgerDoesNotDuplicateTheAdd() = runTest {
        // run 1: the batch is applied, then the process "dies" before anything is recorded or answered
        book.afterExecute = { throw kotlinx.coroutines.CancellationException("process died") }
        api.fetches += page(add("a"))
        try { runner.run(0) } catch (e: kotlinx.coroutines.CancellationException) {}
        assertEquals(1, book.batches.size); assertNull(store.entry("a")); assertTrue(api.posted.isEmpty())
        // run 2: the server offers the same change again: the contact is found by its marker, nothing is inserted again
        book.afterExecute = null
        api.fetches += page(add("a"))
        runner.run(0)
        assertEquals(1, book.batches.size)
        assertEquals(listOf(ContactChangeResult.applied("a", "new-key-1")), posted())
    }

    @Test fun aLostResultPostReplaysTheLedgerAndNeverReappliesTheChange() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME); book.contacts["k2"] = contactHandle(2)
        api.fetches += page(add("a"), upd("b"), del("c"))
        api.postAnswers += ContactResultsOutcome.RetryLater(503)
        assertEquals(ApplyOutcome.Retry, runner.run(0))
        val batchesAfterFirst = book.batches.size
        assertEquals(3, batchesAfterFirst); assertEquals(3, store.ledgerSize())
        api.fetches += page(add("a"), upd("b"), del("c"))
        assertEquals(ApplyOutcome.Done, runner.run(1))
        assertEquals(batchesAfterFirst, book.batches.size)                  // nothing applied twice
        assertEquals(api.posted[0], api.posted[1])                           // the same answers, including the new lookup key
        assertEquals(0, store.ledgerSize())                                  // the server has them: forgotten
    }

    @Test fun anAnsweredFailureIsReplayedAsTheSameFailure() = runTest {
        api.fetches += page(upd("u", "gone")); api.postAnswers += ContactResultsOutcome.RetryLater(null)
        runner.run(0)
        book.contacts["gone"] = contactHandle(1, 10L to DataKinds.NAME)       // it exists now, but the recorded answer stands
        api.fetches += page(upd("u", "gone"))
        runner.run(1)
        assertEquals(listOf(ContactChangeResult.failed("u", "not_found")), api.posted[1]); assertTrue(book.batches.isEmpty())
    }

    @Test fun theLedgerHoldsNoContactContent() = runTest {
        book.contacts["secret-key"] = contactHandle(1, 10L to DataKinds.NAME)
        api.fetches += page(add("a", "client-secret-id"), upd("b", "secret-key")); api.postAnswers += ContactResultsOutcome.RetryLater(null)
        runner.run(0)
        val all = kv.keys().joinToString { it + "=" + kv.get(it) }
        for (s in listOf("Neil", "Anna", "+614", "secret-key", "client-secret-id", "new-key-1")) assertTrue(s, !all.contains(s))
    }

    // ---- paging, caps, convergence ----

    @Test fun pagesAreFollowedByCursorAndEachPageIsAnsweredOnce() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME)
        api.fetches += page(upd("a"), next = "1"); api.fetches += page(upd("b"), next = null)
        runner.run(0)
        assertEquals(listOf(100 to null, 100 to "1", 100 to null), api.fetchCalls)       // then one fresh pass that finds nothing
        assertEquals(listOf(listOf("a"), listOf("b")), api.posted.map { p -> p.map { it.id } })
    }

    @Test fun changesHeldBackUntilAnAddIsConfirmedAreFetchedByTheFreshPass() = runTest {
        api.fetches += page(add("a"))
        book.contacts["new-key-1"] = contactHandle(3, 10L to DataKinds.NAME)
        api.fetches += page(upd("b", "new-key-1"))
        runner.run(0)
        assertEquals(listOf("a", "b"), posted().map { it.id }); assertEquals(State.Applied, posted()[1].state)
    }

    @Test fun aChangeTheServerOffersAgainInTheSameRunIsNotAppliedAgain() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME)
        api.fetches += page(upd("a")); api.fetches += page(upd("a"))              // the server did not record the answer
        runner.run(0)
        assertEquals(1, book.batches.size); assertEquals(1, posted().size)
    }

    @Test fun theRunIsCappedAndAFollowUpIsRequested() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME)
        repeat(6) { p -> api.fetches += page(*Array(100) { upd("c$p-$it") }, next = "x") }
        assertEquals(ApplyOutcome.More, runner.run(0))
        assertEquals(ContactsApplyRunner.MAX_CHANGES_PER_RUN, posted().size)
        assertTrue(api.posted.all { it.size <= 100 })
    }

    @Test fun afterApplyRunsOnlyWhenSomethingWasApplied() = runTest {
        api.fetches += page(upd("u", "gone")); runner.run(0); assertEquals(0, afterApply)
        api.fetches += page(del("d", "gone")); runner.run(0); assertEquals(1, afterApply)
    }

    // ---- server and network outcomes ----

    @Test fun rateLimitedFetchDefersWithTheServersWaitClamped() = runTest {
        api.fetches += ContactChangesOutcome.RateLimited(5)
        assertEquals(ApplyOutcome.RetryAfter(30), runner.run(0))
        api.fetches += ContactChangesOutcome.RateLimited(999_999)
        assertEquals(ApplyOutcome.RetryAfter(3_600), runner.run(0))
    }

    @Test fun transientFetchFailureRetriesThenGivesUp() = runTest {
        api.fetches += ContactChangesOutcome.RetryLater(503); assertEquals(ApplyOutcome.Retry, runner.run(0))
        assertEquals("server_503", store.status()!!.error)
        api.fetches += ContactChangesOutcome.RetryLater(null); assertEquals(ApplyOutcome.Done, runner.run(ContactsApplyRunner.MAX_ATTEMPTS - 1))
    }

    @Test fun aRefusedResultPostIsNotRetriedForever() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME)
        api.fetches += page(upd("a")); api.postAnswers += ContactResultsOutcome.Rejected(422)
        assertEquals(ApplyOutcome.Done, runner.run(0)); assertEquals("http_422", store.status()!!.error)
        assertEquals(1, store.ledgerSize())
    }

    @Test fun aRemovedDeviceEndsTheRunWithoutRecordingAnything() = runTest {
        api.fetchThrow = DeviceRemovedException()
        assertEquals(ApplyOutcome.Done, runner.run(0)); assertNull(store.status())
    }

    @Test fun statusAccumulatesTheAppliedTotal() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME)
        api.fetches += page(upd("a"), upd("b")); runner.run(0)
        t += 5_000; api.fetches += page(upd("c")); runner.run(0)
        assertEquals(ContactsApplyStatus(3, t, t, null), store.status())
    }

    // ---- Task 69 H3 / H4 ----

    @Test fun aStaleKeyIsNeverUpdatedOrDeleted() = runTest {
        book.contacts["k1"] = contactHandle(1, 10L to DataKinds.NAME); book.contacts["k2"] = contactHandle(2)
        book.stale += "k1"; book.stale += "k2"
        api.fetches += page(upd("u", "k1"), del("d", "k2"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.failed("u", "stale_key"), ContactChangeResult.failed("d", "stale_key")), posted())
        assertTrue(book.batches.isEmpty()); assertEquals(2, book.contacts.size)
    }

    @Test fun aDeleteByTheIdFallbackKeyIsRefusedButAnUpdateIsApplied() = runTest {
        book.contacts["c42"] = contactHandle(42, 10L to DataKinds.NAME)
        api.fetches += page(del("d", "c42"), upd("u", "c42"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.rejected("d", "unstable_key"), ContactChangeResult.applied("u")), posted())
        assertTrue(book.batches.single().none { it is ProviderOp.DeleteRaw }); assertTrue("c42" in book.contacts)
    }

    @Test fun aDeleteByAGoneIdFallbackKeyIsAlreadyDone() = runTest {
        api.fetches += page(del("d", "c42"))
        runner.run(0)
        assertEquals(listOf(ContactChangeResult.applied("d")), posted()); assertTrue(book.batches.isEmpty())
    }

    @Test fun aReplayedAppliedAddIsAppliedWithItsKeyAgain() = runTest {
        api.postAnswers += ContactResultsOutcome.RetryLater(null)          // the results POST is lost: the ledger keeps the answer
        api.fetches += page(add("a", "cid-1"))
        runner.run(0)
        assertEquals(ContactChangeResult.applied("a", "new-key-1"), posted().single())
        // The server offers the change again (replayed from the ledger). The marker finds the contact (whatever its account): applied.
        api.fetches += page(add("a", "cid-1"))
        runner.run(0)
        assertEquals(ContactChangeResult.applied("a", "new-key-1"), posted().last()); assertEquals(1, book.batches.size)
    }

    @Test fun aReplayedAddWhoseContactWasDeletedSinceIsNotFound() = runTest {
        api.postAnswers += ContactResultsOutcome.RetryLater(null)
        api.fetches += page(add("a", "cid-1")); runner.run(0)
        book.byClient.clear()
        api.fetches += page(add("a", "cid-1")); runner.run(0)
        assertEquals(ContactChangeResult.failed("a", "not_found"), posted().last()); assertEquals(1, book.batches.size)
    }
}
