package com.a42r.smsgateway.auth

import com.a42r.smsgateway.data.KeyValueStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.security.MessageDigest
import java.util.Random

/** A ring kept for the approval screen, with the three numbers chosen once for its request id (stable across rotation and process death). */
@Serializable
data class StoredAuth(
    val rid: String, val ts: Long, val aid: String, val n: Int, val st: String, val exp: Long, val m: String? = null,
    val choices: List<Int>,
) {
    fun ring() = AuthRing(rid, ts, aid, n, st, exp, m)
}

/**
 * Pending sign-in rings by request id (§5.1 "Local store") plus the single-use ledger:
 *  - a ring is kept until `exp` + [KEEP_AFTER_EXP_S], then purged;
 *  - a decided (or resolved/expired) request is remembered by the SHA-256 of its `st` and by its `rid` until `exp` + [LEDGER_KEEP_S],
 *    so a replayed or re-sent push (a new push_id with the same `st`) can never show the request a second time.
 * Lives in its own encrypted store (the values are secret-ish: `st`, `n`, account id, mobile). Wiped with the pairing
 * ([com.a42r.smsgateway.pairing.PairingDataWiper]). Never logs anything.
 */
class AuthRequestStore(
    private val kv: KeyValueStore,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 },
    private val random: Random = java.security.SecureRandom(),
) {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }
    private val _changes = MutableStateFlow(0)
    /** Bumped on every change: the main screen card and an open approval screen re-read the store. */
    val changes: StateFlow<Int> get() = _changes

    /**
     * Stores [ring] unless its `st` or `rid` was already decided/resolved (false then). A second ring for the same rid (a resend:
     * new push_id, same st) keeps the numbers chosen the first time.
     */
    fun accept(ring: AuthRing): StoredAuth? = synchronized(lock) {
        purgeLocked()
        if (spentLocked(ring.rid, ring.st)) return null
        val old = loadLocked(ring.rid)
        val choices = old?.choices?.takeIf { old.n == ring.n && AuthChoices.valid(ring.n, it) } ?: AuthChoices.make(ring.n, random)
        val rec = StoredAuth(ring.rid, ring.ts, ring.aid, ring.n, ring.st, ring.exp, ring.m, choices)
        if (old == rec) return rec
        if (!kv.put(RING + ring.rid, json.encodeToString(StoredAuth.serializer(), rec))) return null
        bump(); rec
    }

    fun get(rid: String): StoredAuth? = synchronized(lock) { loadLocked(rid)?.takeIf { nowS() <= it.exp + KEEP_AFTER_EXP_S } }

    /** Requests that can still be answered (not expired), oldest first. */
    fun pending(): List<StoredAuth> = synchronized(lock) {
        val now = nowS()
        kv.keys().filter { it.startsWith(RING) }.mapNotNull { loadLocked(it.removePrefix(RING)) }.filter { it.exp > now }.sortedBy { it.ts }
    }

    fun isSpent(rid: String, st: String): Boolean = synchronized(lock) { spentLocked(rid, st) }
    /** True once `auth_resolved` (or the server's view) said [rid] is over without this phone deciding it. */
    fun isResolvedElsewhere(rid: String): Boolean = synchronized(lock) { kv.get(RES + rid) != null }

    /**
     * The phone answered [rid] (or the server said it is over, [elsewhere] = true): remember it as used and forget the ring.
     */
    fun markDone(rid: String, elsewhere: Boolean = false) = synchronized(lock) {
        val rec = loadLocked(rid)
        val until = (rec?.exp ?: nowS()) + LEDGER_KEEP_S
        rec?.let { kv.put(ST + hash(it.st), until.toString()) }
        kv.put(RID + rid, until.toString())
        if (elsewhere) kv.put(RES + rid, until.toString())
        kv.remove(RING + rid)
        bump()
    }

    /** Drops expired rings and old ledger entries. */
    fun purge() = synchronized(lock) { purgeLocked() }

    /** Wipe (unpair / server removal): every ring and the ledger. */
    fun clear() = synchronized(lock) { kv.keys().filter { it.startsWith(PREFIX) }.forEach { kv.remove(it) }; bump() }

    private fun spentLocked(rid: String, st: String) = kv.get(RID + rid) != null || kv.get(ST + hash(st)) != null

    private fun loadLocked(rid: String): StoredAuth? = kv.get(RING + rid)?.let {
        runCatching { json.decodeFromString(StoredAuth.serializer(), it) }.getOrNull()?.takeIf { r -> r.rid == rid && AuthChoices.valid(r.n, r.choices) }
    }

    private fun purgeLocked() {
        val now = nowS()
        var changed = false
        for (k in kv.keys()) {
            if (!k.startsWith(PREFIX)) continue
            val gone = when {
                k.startsWith(RING) -> loadLocked(k.removePrefix(RING))?.let { now > it.exp + KEEP_AFTER_EXP_S } ?: true
                else -> (kv.get(k)?.toLongOrNull() ?: 0L) < now
            }
            if (gone) { kv.remove(k); changed = true }
        }
        if (changed) bump()
    }

    private fun bump() { _changes.value = _changes.value + 1 }

    private fun hash(st: String): String =
        MessageDigest.getInstance("SHA-256").digest(st.toByteArray()).joinToString("") { "%02x".format(it) }.take(32)

    companion object {
        const val KEEP_AFTER_EXP_S = 60L
        const val LEDGER_KEEP_S = 600L
        private const val PREFIX = "auth."
        private const val RING = "auth.ring."
        private const val ST = "auth.st."
        private const val RID = "auth.rid."
        private const val RES = "auth.res."
    }
}
