package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.data.KeyValueStore

/** The outcome of the last sync run. [error] is a short code (`http_422`, `network`, `server_503`, `rate_limited`, ...), never content. */
data class ContactsSyncResult(val timeMs: Long, val count: Int, val ok: Boolean, val truncated: Boolean, val error: String?)

/**
 * Sync STATE only: times, counts, an error code and two flags. No name, number, label or contact id is ever stored here.
 * Keys are `ct_*` in the plain state store, so `GatewayState.clear()` and [clear] both forget them on unpair / wipe.
 */
class ContactsSyncStore(private val kv: KeyValueStore) {
    fun record(r: ContactsSyncResult) {
        write("ct_last", r)
        if (r.ok) write("ct_ok", r)
    }

    fun lastResult(): ContactsSyncResult? = read("ct_last")
    /** The last run that succeeded (the status line still says "synced N, then" while a later run failed). */
    fun lastOk(): ContactsSyncResult? = read("ct_ok")

    /** Start times of recent event-driven uploads (see [ContactsThrottle]); a planned trailing run counts at its planned time. */
    fun triggerTimes(): List<Long> = kv.get("ct_trig")?.split(",")?.mapNotNull { it.toLongOrNull() } ?: emptyList()

    fun addTrigger(atMs: Long, nowMs: Long) {
        val l = ContactsThrottle.prune(nowMs, triggerTimes() + atMs)
        kv.put("ct_trig", l.joinToString(","))
    }

    /** When the pending trailing run is due (null = none). */
    var trailingAtMs: Long?
        get() = kv.get("ct_trail")?.toLongOrNull()
        set(v) { if (v == null) kv.remove("ct_trail") else kv.put("ct_trail", v.toString()) }

    /** The READ_CONTACTS state last acted on: lets a resume tell "just granted" / "just revoked" from "unchanged". */
    var permissionWas: Boolean?
        get() = when (kv.get("ct_perm")) { "1" -> true; "0" -> false; else -> null }
        set(v) { if (v == null) kv.remove("ct_perm") else kv.put("ct_perm", if (v) "1" else "0") }

    /**
     * SHA-256 (hex) of the canonical JSON of the last snapshot the server accepted (all pages, in order). Not reversible into names
     * or numbers in practice; lets an observer run skip an unchanged address book. `ct_*`: forgotten with the rest on every wipe.
     */
    var snapshotHash: String?
        get() = kv.get("ct_hash")
        set(v) { if (v == null) kv.remove("ct_hash") else kv.put("ct_hash", v) }

    fun clear() { kv.keys().filter { it.startsWith("ct_") }.forEach { kv.remove(it) } }

    private fun write(key: String, r: ContactsSyncResult) {
        kv.put(key, listOf(r.timeMs, r.count, if (r.ok) 1 else 0, if (r.truncated) 1 else 0, r.error.orEmpty()).joinToString(","))
    }

    private fun read(key: String): ContactsSyncResult? {
        val p = kv.get(key)?.split(",", limit = 5) ?: return null
        if (p.size != 5) return null
        return ContactsSyncResult(p[0].toLongOrNull() ?: return null, p[1].toIntOrNull() ?: return null, p[2] == "1", p[3] == "1", p[4].ifEmpty { null })
    }
}
