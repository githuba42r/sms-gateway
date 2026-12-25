package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.data.KeyValueStore

/** What the last apply runs did: a running total, the time of the last run that applied something, and the last error code. */
data class ContactsApplyStatus(val totalApplied: Int, val lastAppliedMs: Long?, val lastRunMs: Long, val error: String?)

/** One recorded answer: replayed instead of re-applying when the server offers the change again (a crash, a lost result POST). */
data class LedgerEntry(val state: ContactChangeResult.State, val reason: String?, val timeMs: Long)

/**
 * The apply ledger and the apply status. STATE only: change ids (random server ids), answer states and reason codes, counts, times.
 * No name, number, note, lookup key or client id is stored: an applied add finds its new lookup key again through the marker on
 * the contact it created. Keys are `ct_ap_*` in the contacts state store, so [ContactsSyncStore.clear] (every unpair / wipe path)
 * forgets them too.
 */
class ContactsApplyStore(private val kv: KeyValueStore, private val now: () -> Long = { System.currentTimeMillis() }) {

    fun entry(changeId: String): LedgerEntry? {
        val p = kv.get(LEDGER + changeId)?.split(",", limit = 3) ?: return null
        if (p.size != 3) return null
        val st = ContactChangeResult.State.values().firstOrNull { it.wire == p[1] } ?: return null
        return LedgerEntry(st, p[2].ifEmpty { null }, p[0].toLongOrNull() ?: return null)
    }

    fun record(changeId: String, state: ContactChangeResult.State, reason: String?) {
        kv.put(LEDGER + changeId, "${now()},${state.wire},${reason.orEmpty()}")
        prune()
    }

    /** The server has the answer: the change will not be offered again. */
    fun acknowledged(changeIds: Collection<String>) { changeIds.forEach { kv.remove(LEDGER + it) } }

    fun ledgerSize(): Int = kv.keys().count { it.startsWith(LEDGER) }

    /** Bounded: entries older than the server's 30-day expiry go, then the oldest beyond [MAX_ENTRIES]. */
    private fun prune() {
        val entries = kv.keys().filter { it.startsWith(LEDGER) }.mapNotNull { k -> entry(k.removePrefix(LEDGER))?.let { k to it.timeMs } }
        val t = now()
        entries.filter { t - it.second > EXPIRY_MS }.forEach { kv.remove(it.first) }
        val live = entries.filter { t - it.second <= EXPIRY_MS }.sortedBy { it.second }
        if (live.size > MAX_ENTRIES) live.take(live.size - MAX_ENTRIES).forEach { kv.remove(it.first) }
    }

    fun status(): ContactsApplyStatus? {
        val p = kv.get(STATUS)?.split(",", limit = 4) ?: return null
        if (p.size != 4) return null
        return ContactsApplyStatus(p[0].toIntOrNull() ?: return null, p[1].toLongOrNull(), p[2].toLongOrNull() ?: return null, p[3].ifEmpty { null })
    }

    /** One finished run: [applied] changes were applied in it ([error] = a short code when the run ended on a problem). */
    fun recordRun(applied: Int, error: String?) {
        val old = status(); val t = now()
        val total = ((old?.totalApplied ?: 0) + applied).coerceAtMost(MAX_TOTAL)
        val lastApplied = if (applied > 0) t else old?.lastAppliedMs
        kv.put(STATUS, "$total,${lastApplied ?: ""},$t,${error.orEmpty()}")
    }

    /** When the app-start check last asked the server (so a burst of process starts asks once). */
    var lastCheckMs: Long?
        get() = kv.get(CHECK)?.toLongOrNull()
        set(v) { if (v == null) kv.remove(CHECK) else kv.put(CHECK, v.toString()) }

    companion object {
        const val MAX_ENTRIES = 1_000
        const val EXPIRY_MS = 31L * 24 * 3_600_000
        private const val MAX_TOTAL = 1_000_000
        private const val LEDGER = "ct_ap_l."
        private const val STATUS = "ct_ap_stat"
        private const val CHECK = "ct_ap_check"
    }
}
