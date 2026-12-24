package com.a42r.smsgateway.contacts

import android.util.Log
import com.a42r.smsgateway.net.ContactsPageOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.security.SecureRandom
import java.util.Base64

sealed interface ContactsRunOutcome {
    /** Finished: success, or an error retrying cannot fix (recorded for the UI). */
    object Done : ContactsRunOutcome
    /** Transient failure: WorkManager exponential backoff (the whole snapshot restarts with a new sync_id). */
    object Retry : ContactsRunOutcome
    /** 429: a delayed one-time follow-up after the server's Retry-After, never a hot loop. */
    data class RetryAfter(val seconds: Long) : ContactsRunOutcome
}

/**
 * One snapshot upload (docs/api.md): a fresh random sync_id, pages of at most 500 contacts and 1 MB with seq 0.., `final:true` on the
 * last (an empty address book is one empty final page), at most 20 000 contacts. Runs are serialised (the server would otherwise let
 * two interleaved snapshots supersede each other). Reading happens on the IO dispatcher. Logs carry counts and codes only.
 */
class ContactsUploader(
    private val api: GatewayApi,
    private val reader: ContactsReader,
    private val store: ContactsSyncStore,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val newSyncId: () -> String = ::randomSyncId,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val pause: suspend (Long) -> Unit = { delay(it) },
    /** READ_CONTACTS is gone: the periodic work and the observer must stop. */
    private val onPermissionLost: () -> Unit = {},
) {
    private val mutex = Mutex()

    /** [onlyIfChanged] (the observer's runs): nothing is sent when the snapshot equals the last one the server accepted. */
    suspend fun run(attempt: Int, onlyIfChanged: Boolean = false): ContactsRunOutcome = mutex.withLock {
        if (!reader.canRead()) { onPermissionLost(); return ContactsRunOutcome.Done }
        withContext(io) {
            if (onlyIfChanged && unchanged()) { Log.i(TAG, "contacts unchanged; upload skipped"); ContactsRunOutcome.Done }
            else snapshot(attempt)
        }
    }

    /** One read-only pass: the hash of what an upload would send now, compared with the last accepted snapshot. */
    private fun unchanged(): Boolean {
        val last = store.snapshotHash ?: return false
        return try {
            val h = SnapshotHash()
            reader.open().use { s -> var n = 0; while (n < MAX_CONTACTS && s.hasNext()) { h.add(s.next()); n++ } }
            h.hex() == last
        } catch (e: Exception) { false }          // unreadable now: let the normal run decide (and record) what happens
    }

    /** Canonical: the exact JSON objects that are uploaded, in order, newline separated. */
    private class SnapshotHash {
        private val md = java.security.MessageDigest.getInstance("SHA-256")
        fun add(c: Contact) { md.update(ContactsJson.contact(c).toString().toByteArray(Charsets.UTF_8)); md.update(10) }
        fun hex(): String = md.digest().joinToString("") { "%02x".format(it) }
    }

    private class Failed(val outcome: ContactsRunOutcome) : Exception(null, null, false, false)

    private suspend fun snapshot(attempt: Int): ContactsRunOutcome {
        var restarts = 0
        while (true) {
            try {
                val hash = SnapshotHash()
                val r = upload(hash)
                store.record(ContactsSyncResult(now(), r.first, true, r.second, null))
                store.snapshotHash = hash.hex()
                Log.i(TAG, "contacts synced count=${r.first} truncated=${r.second}")
                return ContactsRunOutcome.Done
            } catch (e: Superseded) {
                // (the hash of a superseded attempt is dropped with it)
                if (restarts++ == 0) { Log.i(TAG, "snapshot superseded, restarting once"); continue }
                return record("superseded")
            } catch (e: CancellationException) { throw e
            } catch (e: Failed) { return e.outcome
            } catch (e: TransientFailure) {
                if (attempt + 1 < MAX_ATTEMPTS) return ContactsRunOutcome.Retry
                return record(e.code)
            } catch (e: SecurityException) { onPermissionLost(); return ContactsRunOutcome.Done
            } catch (e: DeviceRemovedException) { return ContactsRunOutcome.Done           // wiped by the shared handler: nothing to record
            } catch (e: PairingInvalidException) { return record("unauthorized")
            } catch (e: NotPairedException) { return ContactsRunOutcome.Done
            } catch (e: Exception) { Log.w(TAG, "contacts sync failed: ${e.javaClass.simpleName}"); return record("read_failed") }
        }
    }

    private class Superseded : Exception(null, null, false, false)
    private class TransientFailure(val code: String) : Exception(null, null, false, false)

    private fun record(error: String): ContactsRunOutcome {
        store.record(ContactsSyncResult(now(), 0, false, false, error)); Log.i(TAG, "contacts sync error=$error"); return ContactsRunOutcome.Done
    }

    /** Returns (contacts uploaded, truncated). Throws for every non-success outcome. */
    private suspend fun upload(hash: SnapshotHash): Pair<Int, Boolean> {
        val syncId = newSyncId()
        val stream = reader.open()
        try {
            var seq = 0; var taken = 0; var truncated = false
            var carry: Contact? = null
            val page = ArrayList<Contact>()
            while (true) {
                page.clear(); var bytes = ContactsJson.OVERHEAD
                while (page.size < PAGE_CONTACTS && taken + page.size < MAX_CONTACTS) {
                    val c = carry ?: (if (stream.hasNext()) stream.next() else null) ?: break
                    carry = null
                    val sz = ContactsJson.size(c)
                    if (page.isNotEmpty() && bytes + sz > PAGE_BYTES) { carry = c; break }
                    page += c; bytes += sz
                }
                val more = carry != null || stream.hasNext()
                val final = !more || taken + page.size >= MAX_CONTACTS
                if (final && more) truncated = true
                send(syncId, seq, final, page.toList())
                page.forEach(hash::add)
                taken += page.size
                if (final) return taken to truncated
                seq++
            }
        } finally { runCatching { stream.close() } }
    }

    /** One page, retried in place (same sync_id, seq and bytes: the server accepts a resend) on 5xx / network. */
    private suspend fun send(syncId: String, seq: Int, final: Boolean, page: List<Contact>) {
        var tries = 0
        while (true) {
            val out = try { api.uploadContacts(syncId, seq, final, page) } catch (e: GatewayIoException) { ContactsPageOutcome.RetryLater(null) }
            when (out) {
                ContactsPageOutcome.Ok -> return
                ContactsPageOutcome.Superseded -> throw Superseded()
                is ContactsPageOutcome.RateLimited -> {
                    record("rate_limited")
                    throw Failed(ContactsRunOutcome.RetryAfter((out.retryAfterS ?: DEFAULT_RETRY_AFTER_S).coerceIn(MIN_RETRY_AFTER_S, MAX_RETRY_AFTER_S)))
                }
                is ContactsPageOutcome.Rejected -> throw Failed(record("http_${out.http}"))
                is ContactsPageOutcome.RetryLater -> {
                    if (++tries >= PAGE_TRIES) throw TransientFailure(out.http?.let { "server_$it" } ?: "network")
                    pause(PAGE_PAUSE_MS * tries)
                }
            }
        }
    }

    companion object {
        const val PAGE_CONTACTS = 500
        const val MAX_CONTACTS = 20_000
        /** Under the server's 1 MB request limit with room to spare. */
        const val PAGE_BYTES = 900_000
        const val PAGE_TRIES = 3
        const val PAGE_PAUSE_MS = 2_000L
        const val MAX_ATTEMPTS = 5
        const val MIN_RETRY_AFTER_S = 30L
        const val MAX_RETRY_AFTER_S = 3_600L
        const val DEFAULT_RETRY_AFTER_S = 120L
        private const val TAG = "GwContacts"

        /** 16 random bytes as base64url: 22 characters. */
        fun randomSyncId(): String = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(16).also { SecureRandom().nextBytes(it) })
    }
}
