package com.a42r.smsgateway.notice

import android.util.Log
import com.a42r.smsgateway.data.KeyValueStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull

/**
 * The `notice` doorbell (Task 74b, docs/api.md "Number uniqueness"): `{kind: "number_conflict", ts}`. Someone on this server tried
 * to register this phone's number (or this phone) on ANOTHER account; the server refused it and told the administrator. The ring
 * carries nothing about that account. The phone shows a normal-priority notification on the low-key "Account notices" channel and a
 * one-line banner on the main (status) screen until the user dismisses it.
 */
object AccountNotice {
    const val KIND_NUMBER_CONFLICT = "number_conflict"
    /** The server's push id form for this ring (server/smsgw/numberconflict.py; docs/test-vectors-notice.json). */
    const val PUSH_PREFIX = "notice-"
    const val CHANNEL_ID = "account_notices"
    const val NOTIFICATION_ID = 7401
    /** One fixed request code for the tap intent (never a hash of server data). */
    const val REQUEST_CODE = 7401

    /** The accepted notice, or null when the ring is not one this app understands (dropped, nothing shown). */
    fun parse(pushId: String, fields: JsonObject): Notice? {
        if (!pushId.startsWith(PUSH_PREFIX)) return null
        val kind = (fields["kind"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return null
        if (kind != KIND_NUMBER_CONFLICT) return null
        val ts = (fields["ts"] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull ?: return null
        if (ts <= 0) return null
        return Notice(kind, ts)
    }

    /** A host name for display (from the paired server URL); anything odd gives null (the text then says "your server"). */
    fun host(serverUrl: String?): String? = com.a42r.smsgateway.auth.AuthNotificationPolicy.host(serverUrl)
}

data class Notice(val kind: String, val ts: Long)

/** Posts the notice notification ([AndroidNoticeNotifier]); a fake in JVM tests. */
fun interface NoticeNotifier { fun show(n: Notice) }

/**
 * The banner state, in plain prefs: the newest notice time and the time the user dismissed up to. A later notice shows the banner
 * again; an older or repeated one does not. Forgotten with the pairing (another pairing means another account).
 */
class NoticeStore(private val kv: KeyValueStore) {
    private val _banner = MutableStateFlow(read())
    val banner: StateFlow<Long?> = _banner.asStateFlow()

    private fun long(k: String) = kv.get(k)?.toLongOrNull()
    private fun read(): Long? { val last = long(LAST) ?: return null; return last.takeIf { it > (long(DISMISSED) ?: 0L) } }

    /** True when this notice is new (newer than every earlier one). */
    @Synchronized fun record(ts: Long): Boolean {
        if (ts <= (long(LAST) ?: 0L)) return false
        kv.put(LAST, ts.toString())
        _banner.value = read()
        return true
    }

    @Synchronized fun dismiss() { long(LAST)?.let { kv.put(DISMISSED, it.toString()) }; _banner.value = read() }

    @Synchronized fun forget() { kv.remove(LAST); kv.remove(DISMISSED); _banner.value = null }

    fun refresh() { _banner.value = read() }

    private companion object { const val LAST = "number_conflict_ts"; const val DISMISSED = "number_conflict_dismissed_ts" }
}

/** The doorbell's target: store first (the banner works without the notification permission), then notify once per new notice. */
class NoticeInbox(private val store: NoticeStore, private val notifier: NoticeNotifier) {
    fun onNotice(n: Notice): Boolean {
        val fresh = store.record(n.ts)
        if (fresh) runCatching { notifier.show(n) }.onFailure { e -> Log.w(TAG, "notice notify failed: ${e.javaClass.simpleName}") }
        Log.i(TAG, "notice ${n.kind} ${if (fresh) "shown" else "repeat"}")
        return true
    }

    fun forget() = store.forget()

    private companion object { const val TAG = "GwNotice" }
}
