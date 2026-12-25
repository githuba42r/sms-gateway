package com.a42r.smsgateway.auth

import android.util.Log

/** Shows and cancels the sign-in notification (Android: [AndroidAuthNotifier]); a fake in JVM tests. */
interface AuthNotifier {
    fun show(a: StoredAuth)
    fun cancel(rid: String)
    fun cancelAll()
}

/** What the doorbell needs to accept an `auth` ring: the feature switch, the paired account id and the single-use ledger. */
interface AuthDoorbellPolicy {
    /** "Approve sign-ins on this phone" (D21). Off: `auth` rings are dropped (`auth_resolved` is still honoured). */
    fun enabled(): Boolean
    /** The paired account's id (`GET /api/v1/device/account`, cached in the pairing); null = not known yet. */
    fun pairedAccountId(): String?
    fun isSpent(rid: String, st: String): Boolean

    object Disabled : AuthDoorbellPolicy {
        override fun enabled() = false
        override fun pairedAccountId(): String? = null
        override fun isSpent(rid: String, st: String) = false
    }
}

/**
 * The phone-side state of sign-in requests: rings from the doorbell or the device GET go into [store] and show a notification;
 * `auth_resolved`, a decision, an expiry or a "no longer pending" view cancel it. Small and synchronous: the FCM thread calls it
 * (an encrypted-prefs write and a notify, milliseconds; nothing else runs there). Logs only the first 6 characters of the rid.
 */
class AuthInbox(
    private val store: AuthRequestStore,
    private val notifier: AuthNotifier,
    private val enabledFlag: () -> Boolean,
    private val accountId: () -> String?,
) : AuthDoorbellPolicy {
    override fun enabled() = enabledFlag()
    override fun pairedAccountId() = accountId()
    override fun isSpent(rid: String, st: String) = store.isSpent(rid, st)

    /** A validated push ring: stored and notified. False if it was already decided or could not be stored. */
    fun onRing(ring: AuthRing): Boolean {
        val rec = store.accept(ring) ?: return false.also { Log.i(TAG, "ring ${short(ring.rid)} not shown: spent or store") }
        runCatching { notifier.show(rec) }.onFailure { e -> Log.w(TAG, "ring ${short(ring.rid)} notify failed: ${e.javaClass.simpleName}") }
        Log.i(TAG, "ring ${short(ring.rid)} shown")
        return true
    }

    /** `auth_resolved`: another phone (or the browser) ended it. */
    fun onResolved(rid: String) {
        store.markDone(rid, elsewhere = true)
        runCatching { notifier.cancel(rid) }
        Log.i(TAG, "ring ${short(rid)} resolved")
    }

    /**
     * The answer of `GET /device/auth/pending` (app open or resume): the listed requests are stored (no new notification: the app
     * is open and shows the card), and stored ones the server no longer lists are over.
     */
    fun onPendingList(rings: List<AuthRing>) {
        val listed = rings.map { it.rid }.toSet()
        for (old in store.pending()) if (old.rid !in listed) onResolved(old.rid)
        for (r in rings) store.accept(r)
    }

    /** This phone sent a decision that the server answered (any final answer), or the request expired. */
    fun onDone(rid: String, elsewhere: Boolean = false) {
        store.markDone(rid, elsewhere)
        runCatching { notifier.cancel(rid) }
    }

    fun forget() { runCatching { store.clear() }; runCatching { notifier.cancelAll() } }

    companion object {
        private const val TAG = "GwAuth"
        fun short(rid: String) = rid.take(6)
    }
}
