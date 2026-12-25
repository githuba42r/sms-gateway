package com.a42r.smsgateway.contacts

import android.util.Log
import com.a42r.smsgateway.net.ContactChangesOutcome
import com.a42r.smsgateway.net.ContactResultsOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

sealed interface ApplyOutcome {
    object Done : ApplyOutcome
    /** Transient failure: WorkManager exponential backoff. */
    object Retry : ApplyOutcome
    /** 429: a delayed follow-up after the server's Retry-After. */
    data class RetryAfter(val seconds: Long) : ApplyOutcome
    /** The per-run cap was reached with more waiting: queue another run. */
    object More : ApplyOutcome
}

/**
 * Applies the contact edits made in the web app (docs/contacts.md, "Device protocol"): GET the pending changes (paged), apply each
 * to the address book, POST one result per change, then (if READ_CONTACTS is granted) let the snapshot sync run so the server's view
 * converges. Idempotent by change id through [ContactsApplyStore]: a change answered before a crash or a lost result POST is
 * replayed from the ledger, and an add first looks for the contact it already created. Never deletes anything a change does not
 * name. Logs carry counts and codes only.
 */
class ContactsApplyRunner(
    private val api: GatewayApi,
    private val book: ContactsBook,
    private val store: ContactsApplyStore,
    /** After this run applied something: sync the snapshot (the caller checks READ_CONTACTS). */
    private val afterApply: () -> Unit = {},
    private val io: CoroutineDispatcher = Dispatchers.IO,
) {
    private val mutex = Mutex()

    suspend fun run(attempt: Int): ApplyOutcome = mutex.withLock { withContext(io) { runLocked(attempt) } }

    private suspend fun runLocked(attempt: Int): ApplyOutcome {
        var applied = 0
        var handled = 0
        val seen = HashSet<String>()
        var outcome: ApplyOutcome = ApplyOutcome.Done
        var error: String? = null
        try {
            // A fresh pass (no cursor) after every posted page: changes held back until an earlier one is confirmed are offered then.
            passes@ while (true) {
                var cursor: String? = null
                var fresh = 0
                while (true) {
                    val page = when (val r = api.fetchContactChanges(ContactChangesJson.PAGE_LIMIT, cursor)) {
                        is ContactChangesOutcome.Ok -> r.page
                        is ContactChangesOutcome.RateLimited -> { error = "rate_limited"; outcome = ApplyOutcome.RetryAfter((r.retryAfterS ?: DEFAULT_RETRY_AFTER_S).coerceIn(MIN_RETRY_AFTER_S, MAX_RETRY_AFTER_S)); break@passes }
                        is ContactChangesOutcome.Rejected -> { error = "http_${r.http}"; break@passes }
                        is ContactChangesOutcome.RetryLater -> { error = r.http?.let { "server_$it" } ?: "network"; outcome = if (attempt + 1 < MAX_ATTEMPTS) ApplyOutcome.Retry else ApplyOutcome.Done; break@passes }
                    }
                    val todo = page.changes.filter { seen.add(it.id) }.take(MAX_CHANGES_PER_RUN - handled)
                    if (todo.isNotEmpty()) {
                        fresh += todo.size; handled += todo.size
                        val results = apply(todo)
                        applied += results.count { it.state == ContactChangeResult.State.Applied }
                        when (val post = post(results)) {
                            null -> store.acknowledged(results.map { it.id })
                            else -> { outcome = post.first; error = post.second; break@passes }
                        }
                    }
                    if (handled >= MAX_CHANGES_PER_RUN) { outcome = ApplyOutcome.More; break@passes }
                    cursor = page.nextCursor ?: break
                }
                if (fresh == 0) break
            }
        } catch (e: CancellationException) { throw e
        } catch (e: DeviceRemovedException) { return ApplyOutcome.Done                 // wiped by the shared handler: nothing to record
        } catch (e: PairingInvalidException) { error = "unauthorized"
        } catch (e: NotPairedException) { return ApplyOutcome.Done
        } catch (e: GatewayIoException) { error = "network"; outcome = if (attempt + 1 < MAX_ATTEMPTS) ApplyOutcome.Retry else ApplyOutcome.Done
        } catch (e: Exception) { Log.w(TAG, "contacts apply failed: ${e.javaClass.simpleName}"); error = "error" }
        store.recordRun(applied, error)
        Log.i(TAG, "contacts apply handled=$handled applied=$applied error=$error")
        if (applied > 0) try { afterApply() } catch (e: CancellationException) { throw e } catch (e: Exception) { Log.w(TAG, "snapshot not queued: ${e.javaClass.simpleName}") }
        return outcome
    }

    /** null = the server has the results. Otherwise the outcome and error code to end the run with. */
    private suspend fun post(results: List<ContactChangeResult>): Pair<ApplyOutcome, String>? {
        for (batch in results.chunked(ContactChangesJson.PAGE_LIMIT)) when (val r = api.postContactChangeResults(batch)) {
            ContactResultsOutcome.Ok -> {}
            is ContactResultsOutcome.RateLimited -> return ApplyOutcome.RetryAfter((r.retryAfterS ?: DEFAULT_RETRY_AFTER_S).coerceIn(MIN_RETRY_AFTER_S, MAX_RETRY_AFTER_S)) to "rate_limited"
            // The answers stay in the ledger: nothing is applied twice if the server offers the changes again.
            is ContactResultsOutcome.Rejected -> return ApplyOutcome.Done to "http_${r.http}"
            is ContactResultsOutcome.RetryLater -> return ApplyOutcome.Retry to (r.http?.let { "server_$it" } ?: "network")
        }
        return null
    }

    private fun apply(changes: List<ContactChange>): List<ContactChangeResult> = changes.map { c ->
        val known = store.entry(c.id)
        when {
            known != null -> replay(c, known)
            // No permission: say so for every change (never queue them), touch nothing, and keep no ledger entry (a grant counts at once).
            !book.canEdit() -> ContactChangeResult.rejected(c.id, NO_PERMISSION)
            else -> applyOne(c).also { store.record(c.id, it.state, it.reason) }     // a crash before this line is covered by the marker check of an add
        }
    }

    /** A change answered before: the same answer, without touching the address book. An applied add needs its lookup key again. */
    private fun replay(c: ContactChange, e: LedgerEntry): ContactChangeResult = when (e.state) {
        ContactChangeResult.State.Applied ->
            if (c.op != ChangeOp.Add) ContactChangeResult.applied(c.id)
            // The marker is matched whatever account the contact landed in; gone since (the user deleted it): not_found, not "error".
            else c.clientId?.let { cid -> safely { book.findByClientId(cid) } }?.let { ContactChangeResult.applied(c.id, it.take(ContactNormalizer.MAX_ID)) } ?: ContactChangeResult.failed(c.id, NOT_FOUND)
        ContactChangeResult.State.Failed -> ContactChangeResult.failed(c.id, e.reason ?: "error")
        ContactChangeResult.State.Rejected -> ContactChangeResult.rejected(c.id, e.reason ?: "error")
    }

    private fun applyOne(c: ContactChange): ContactChangeResult = try {
        when (c.op) {
            ChangeOp.Add -> {
                val cid = c.clientId ?: return ContactChangeResult.failed(c.id, "bad_change")
                // A crash after the batch but before the ledger: the contact exists, so it is not created twice.
                val key = book.findByClientId(cid) ?: book.execute(ContactOpBuilder.add(c, cid))
                if (key.isNullOrEmpty()) ContactChangeResult.failed(c.id, "error") else ContactChangeResult.applied(c.id, key.take(ContactNormalizer.MAX_ID))
            }
            ChangeOp.Update -> {
                val key = c.key ?: return ContactChangeResult.failed(c.id, "bad_change")
                when (val r = book.resolve(key)) {
                    KeyLookup.Gone -> ContactChangeResult.failed(c.id, NOT_FOUND)
                    KeyLookup.Stale -> ContactChangeResult.failed(c.id, STALE_KEY)         // never a guessed (merged or look-alike) contact
                    is KeyLookup.Found ->
                        if (r.handle.rawContacts.isEmpty()) ContactChangeResult.failed(c.id, NOT_FOUND)
                        else { book.execute(ContactOpBuilder.update(c, r.handle)); ContactChangeResult.applied(c.id) }
                }
            }
            ChangeOp.Delete -> {
                val key = c.key ?: return ContactChangeResult.failed(c.id, "bad_change")
                when (val r = book.resolve(key)) {
                    KeyLookup.Gone -> ContactChangeResult.applied(c.id)                      // already gone counts as applied
                    KeyLookup.Stale -> ContactChangeResult.failed(c.id, STALE_KEY)
                    // A `c<_ID>` key names an aggregate id, which re-aggregation can hand to another contact: never deleted by it.
                    is KeyLookup.Found -> when {
                        ContactKeyResolver.isIdForm(key) -> ContactChangeResult.rejected(c.id, UNSTABLE_KEY)
                        r.handle.rawContacts.isEmpty() -> ContactChangeResult.applied(c.id)
                        else -> { book.execute(ContactOpBuilder.delete(r.handle)); ContactChangeResult.applied(c.id) }
                    }
                }
            }
            ChangeOp.Unknown -> ContactChangeResult.rejected(c.id, "unsupported_op")
        }
    } catch (e: SecurityException) { ContactChangeResult.rejected(c.id, NO_PERMISSION)
    } catch (e: CancellationException) { throw e
    } catch (e: Exception) { providerFailed(e); ContactChangeResult.failed(c.id, "error") }

    private fun providerFailed(e: Exception) { Log.w(TAG, "contact change failed: ${e.javaClass.simpleName}") }

    private inline fun <T> safely(f: () -> T?): T? = try { f() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }

    companion object {
        const val NO_PERMISSION = "no_permission"
        const val NOT_FOUND = "not_found"
        /** The key now resolves to a contact whose own key differs (merged, split, re-created): nothing was touched. */
        const val STALE_KEY = "stale_key"
        /** A delete by the `c<_ID>` fallback key (a contact without a lookup key) is refused: that id is not stable. */
        const val UNSTABLE_KEY = "unstable_key"
        /** At most this many changes per run (the rest in a follow-up run): a runaway queue cannot hold the worker for long. */
        const val MAX_CHANGES_PER_RUN = 500
        const val MAX_ATTEMPTS = 5
        const val MIN_RETRY_AFTER_S = 30L
        const val MAX_RETRY_AFTER_S = 3_600L
        const val DEFAULT_RETRY_AFTER_S = 120L
        private const val TAG = "GwContactsApply"
    }
}
