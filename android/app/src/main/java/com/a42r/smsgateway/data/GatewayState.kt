package com.a42r.smsgateway.data

import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

/**
 * Non-secret operational state: recent doorbell push ids (de-dup, bounded), last doorbell/job status for the UI,
 * metric counters and the "pairing invalid" flag.
 * Nothing here is a key, token, number or message text.
 */
class GatewayState(private val kv: KeyValueStore, private val nowMs: () -> Long = { System.currentTimeMillis() }) {
    private val lock = Any()
    private val listSer = ListSerializer(String.serializer())

    /** True if [pushId] is new (and is now remembered). Keeps the last [MAX_SEEN] ids. */
    fun markSeen(pushId: String): Boolean = synchronized(lock) {
        val seen = readSeen()
        if (pushId in seen) return false
        kv.put(SEEN, Json.encodeToString(listSer, (seen + pushId).takeLast(MAX_SEEN)))
        true
    }
    fun hasSeen(pushId: String): Boolean = synchronized(lock) { pushId in readSeen() }
    fun seenCount(): Int = synchronized(lock) { readSeen().size }
    private fun readSeen(): List<String> = kv.get(SEEN)?.let { runCatching { Json.decodeFromString(listSer, it) }.getOrNull() } ?: emptyList()

    var lastDoorbellMs: Long?
        get() = kv.get("last_doorbell_ms")?.toLongOrNull()
        private set(v) { if (v != null) kv.put("last_doorbell_ms", v.toString()) }
    fun touchDoorbell() { lastDoorbellMs = nowMs() }

    var lastJobState: String? get() = kv.get("last_job_state"); private set(v) { if (v != null) kv.put("last_job_state", v) }
    var lastJobMs: Long? get() = kv.get("last_job_ms")?.toLongOrNull(); private set(v) { if (v != null) kv.put("last_job_ms", v.toString()) }
    fun setLastJob(state: String) { lastJobState = state; lastJobMs = nowMs() }

    var pairingInvalid: Boolean
        get() = kv.get("pairing_invalid") == "1"
        set(v) { if (v) kv.put("pairing_invalid", "1") else kv.remove("pairing_invalid") }

    /** The server removed this phone (unpair doorbell, or 401 device_unknown/device_revoked): the unpaired screen says so. Set AFTER [clear]. */
    var removedFromServer: Boolean
        get() = kv.get("removed_from_server") == "1"
        set(v) { if (v) kv.put("removed_from_server", "1") else kv.remove("removed_from_server") }

    /** Why the phone last refused a job by its own limits (parts | premium | country | country_unknown | hour | day | store). */
    var lastLimit: String? get() = kv.get("last_limit"); private set(v) { if (v != null) kv.put("last_limit", v) }
    var lastLimitMs: Long? get() = kv.get("last_limit_ms")?.toLongOrNull(); private set(v) { if (v != null) kv.put("last_limit_ms", v.toString()) }
    fun setLimitHit(detail: String) { lastLimit = detail; lastLimitMs = nowMs() }

    /** True once the SMS permission dialog has been shown (tells "never asked" from "permanently denied"). */
    var smsPermissionAsked: Boolean
        get() = kv.get("sms_perm_asked") == "1"
        set(v) { if (v) kv.put("sms_perm_asked", "1") else kv.remove("sms_perm_asked") }

    /** True once the system dialog for [name] (e.g. "phone", "notifications") was shown: tells "never asked" from "permanently denied". */
    fun permissionAsked(name: String): Boolean = kv.get("perm_asked.$name") == "1"
    fun markPermissionAsked(name: String) { kv.put("perm_asked.$name", "1") }

    /** The setup checklist opens by itself once after a pairing; cleared with everything else on unpair. */
    var setupAutoShown: Boolean
        get() = kv.get("setup_auto_shown") == "1"
        set(v) { if (v) kv.put("setup_auto_shown", "1") else kv.remove("setup_auto_shown") }

    /**
     * An encrypted store ("pairing" | "limits") was reset because its data could not be decrypted any more. Kept here, in the
     * plain non-secret state, so the notice survives even if the encrypted store itself is unusable. Cleared by [clear] (unpair)
     * and, for the pairing, by a successful pairing.
     */
    fun noteStorageReset(store: String) { kv.put("storage_reset.$store", nowMs().toString()) }
    fun storageResetMs(store: String): Long? = kv.get("storage_reset.$store")?.toLongOrNull()
    fun clearStorageReset(store: String) { kv.remove("storage_reset.$store") }

    /** SHA-256 (hex prefix) of the FCM token the server refused with a 4xx: the same token is not PUT again. Never the token itself. */
    var rejectedTokenHash: String?
        get() = kv.get("fcm_rejected_hash")
        set(v) { if (v == null) kv.remove("fcm_rejected_hash") else kv.put("fcm_rejected_hash", v) }

    fun count(name: String) { synchronized(lock) { kv.put("ctr.$name", (counter(name) + 1).toString()) } }
    fun counter(name: String): Int = kv.get("ctr.$name")?.toIntOrNull() ?: 0
    fun counters(): Map<String, Int> = kv.keys().filter { it.startsWith("ctr.") }.associate { it.removePrefix("ctr.") to counter(it.removePrefix("ctr.")) }

    /** Non-secret copy of the paired device id for [PairedDeviceId] (SMS intake while secure storage is unreadable). */
    var pairedDeviceId: String?
        get() = kv.get("paired_device_id")
        set(v) { if (v == null) kv.remove("paired_device_id") else kv.put("paired_device_id", v) }

    /**
     * Forget the pairing's state (unpair / removed by the server). Kept: whether each permission dialog was already shown (Android's
     * "never asked" vs "permanently denied" depends on it, and the phone's permissions do not change with a pairing) and the
     * secure-storage reset notices (about this phone's storage, not the pairing; a successful pairing clears the pairing one).
     */
    fun clear() = synchronized(lock) { kv.keys().filterNot(::survivesClear).forEach { kv.remove(it) } }

    private fun survivesClear(key: String) = key == "sms_perm_asked" || key.startsWith("perm_asked.") || key.startsWith("storage_reset.")

    private companion object { const val SEEN = "seen_push_ids"; const val MAX_SEEN = 200 }
}
