package com.a42r.smsgateway.doorbell

import android.util.Log
import com.a42r.smsgateway.auth.AuthDoorbellPolicy
import com.a42r.smsgateway.auth.AuthParse
import com.a42r.smsgateway.auth.AuthRingParser
import com.a42r.smsgateway.crypto.DoorbellCrypto
import com.a42r.smsgateway.crypto.DoorbellException
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.pairing.ServerUrl
import java.util.Base64

/** What a valid doorbell triggers. */
interface DoorbellActions {
    fun enqueueSend()
    fun requestSync()      // Task 17
    fun requestPing()      // Task 18
    /** The `contacts` doorbell (web "Sync contacts"): upload a fresh snapshot if READ_CONTACTS is granted. */
    fun requestContacts()
    /** The `contacts_apply` doorbell (Task 59): fetch and apply the contact edits made in the web app. */
    fun requestContactsApply() {}
    /** The owner removed this phone from the server: wipe the local pairing if [deviceId] is still the paired device. */
    fun unpair(deviceId: String)
    /** A validated `auth` ring (phone sign-in): store it and show the notification. False = not shown (already decided). */
    fun requestAuth(ring: com.a42r.smsgateway.auth.AuthRing): Boolean = false
    /** `auth_resolved`: the request [rid] is over (another phone decided, the browser cancelled): cancel its notification. */
    fun resolveAuth(rid: String) {}
    /** `notice` (Task 74b): a validated information notice (kind number_conflict): store the banner and notify. */
    fun notice(n: com.a42r.smsgateway.notice.Notice) {}
}

sealed interface DoorbellResult {
    data class Accepted(val type: String) : DoorbellResult
    data class Ignored(val reason: String) : DoorbellResult
}

/**
 * The testable core of GatewayMessagingService: decrypt with the paired push_key, require the paired server's URL,
 * de-duplicate by push_id, then dispatch. Every failure is a silent drop with a counter and a content-free debug log.
 */
class DoorbellProcessor(
    private val store: PairingStore, private val state: GatewayState, private val actions: DoorbellActions,
    private val auth: AuthDoorbellPolicy = AuthDoorbellPolicy.Disabled,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 },
) {

    /** [from] is the FCM message's sender id: a message from any project but the paired one is dropped. */
    fun process(data: Map<String, String>, from: String? = null): DoorbellResult {
        val pairing = store.load() ?: return drop("not_paired")
        pairing.fcm?.gcmSenderId?.let { if (from != it) return drop("wrong_sender") }
        val p = data["p"]; val i = data["i"]
        if (p == null || i == null) return drop("missing_fields")
        val key = decodeKey(pairing.pushKeyB64) ?: return drop("bad_key")
        val (bell, fields) = try { DoorbellCrypto.openWithFields(key, p, i) } catch (e: DoorbellException) { return drop(e.reason) }
        // The phone stores a NORMALISED url (lowercase host, :443 dropped, IDN as punycode); the server sends its raw PUBLIC_URL.
        // Compare both normalised; anything unparsable (or not https) is another server.
        if (sameServer(bell.serverUrl, pairing.serverUrl) != true) return drop("wrong_server")
        if (state.hasSeen(bell.pushId)) return drop("duplicate")
        if (bell.type == "unpair") {
            // Defence in depth: the server rings `unpair` only with a fresh `unpair-<random>` push id (devices.py notify_unpair), never
            // with a job id. A doorbell forged under another ring's push id (for example after an AES-GCM nonce reuse on a `send`
            // retry) therefore can never wipe the pairing.
            if (!bell.pushId.startsWith(UNPAIR_PUSH_PREFIX)) return drop("unpair_bad_push_id")
            // The wipe also clears this de-dup memory and the doorbell time; neither is written again afterwards.
            try { actions.unpair(pairing.deviceId) } catch (e: Exception) { return drop("enqueue_failed") }
            Log.d(TAG, "doorbell accepted type=unpair")
            return DoorbellResult.Accepted("unpair")
        }
        if (bell.type == "auth" || bell.type == "auth_resolved") return authBell(bell.type, bell.pushId, fields)
        if (bell.type == "notice") {
            // Only the server's `notice-<random>` push id and a known kind with a time; anything else is dropped unseen.
            val n = com.a42r.smsgateway.notice.AccountNotice.parse(bell.pushId, fields) ?: return drop("bad_notice")
            try { actions.notice(n) } catch (e: Exception) { return drop("enqueue_failed") }
            return accepted(bell.type, bell.pushId)
        }
        // Remember the push id only after the work was really enqueued: the server's doorbell retries reuse the push_id.
        try {
            when (bell.type) {
                "send" -> actions.enqueueSend()
                "sync" -> actions.requestSync()
                "ping" -> actions.requestPing()
                "contacts" -> actions.requestContacts()
                "contacts_apply" -> actions.requestContactsApply()
            }
        } catch (e: Exception) { return drop("enqueue_failed") }
        state.markSeen(bell.pushId)
        state.touchDoorbell()
        Log.d(TAG, "doorbell accepted type=${bell.type}")
        return DoorbellResult.Accepted(bell.type)
    }

    /**
     * Phone sign-in (§5.1): strict field checks, the paired account, the local expiry and the single-use `st` ledger. A dropped ring
     * counts `doorbell_bad_auth` (plus `auth_<why>`); nothing of its content is logged. The push id is remembered like any other.
     */
    private fun authBell(type: String, pushId: String, fields: kotlinx.serialization.json.JsonObject): DoorbellResult {
        if (type == "auth_resolved") {
            val rid = AuthRingParser.resolvedRid(fields) ?: return badAuth("rid")
            try { actions.resolveAuth(rid) } catch (e: Exception) { return drop("enqueue_failed") }
            return accepted(type, pushId)
        }
        if (!auth.enabled()) return drop("auth_disabled")
        val ring = when (val r = AuthRingParser.fromPush(fields, nowS(), auth.pairedAccountId())) {
            is AuthParse.Bad -> return badAuth(r.reason)
            is AuthParse.Ok -> r.ring
        }
        if (auth.isSpent(ring.rid, ring.st)) return drop("auth_decided")
        val shown = try { actions.requestAuth(ring) } catch (e: Exception) { return drop("enqueue_failed") }
        // False here means the ring could not be stored (the encrypted gw_auth store is unavailable, for example right after a cold start
        // before the user unlocked the phone), not "already decided": that case was dropped above. Counter doorbell_auth_store_unavailable.
        if (!shown) return drop("auth_store_unavailable")
        return accepted(type, pushId)
    }

    private fun accepted(type: String, pushId: String): DoorbellResult {
        state.markSeen(pushId)
        state.touchDoorbell()
        Log.d(TAG, "doorbell accepted type=$type")
        return DoorbellResult.Accepted(type)
    }

    private fun badAuth(why: String): DoorbellResult.Ignored { state.count("auth_$why"); return drop("bad_auth") }

    private fun sameServer(a: String, b: String): Boolean? = try {
        ServerUrl.normalized(ServerUrl.parse(a)) == ServerUrl.normalized(ServerUrl.parse(b))
    } catch (e: Exception) { null }

    private fun drop(reason: String): DoorbellResult.Ignored {
        state.count("doorbell_$reason")
        Log.d(TAG, "doorbell dropped: $reason")
        return DoorbellResult.Ignored(reason)
    }

    private fun decodeKey(b64: String): ByteArray? = try { Base64.getDecoder().decode(b64) } catch (e: IllegalArgumentException) {
        try { Base64.getUrlDecoder().decode(b64) } catch (e2: IllegalArgumentException) { null }
    }

    companion object {
        private const val TAG = "GwDoorbell"
        /** The push id prefix of the server's `unpair` ring (server/smsgw/devices.py; docs/test-vectors-unpair.json). */
        const val UNPAIR_PUSH_PREFIX = "unpair-"
    }
}
