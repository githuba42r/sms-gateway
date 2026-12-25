package com.a42r.smsgateway.contacts

import android.content.Context
import android.database.ContentObserver
import android.os.Handler
import android.os.Looper
import android.provider.ContactsContract

/**
 * One ContentObserver on the contacts provider while the app process is alive (never a background service). Changes are debounced
 * by 5 s; the spacing of uploads is enforced by [ContactsThrottle] in [ContactsCoordinator.onContactsChanged]. The WorkManager content
 * trigger ([com.a42r.smsgateway.work.ContactsTriggerWorker]) covers the time the process is not alive.
 */
class AndroidContactsWatcher(private val context: Context, private val onSettled: () -> Unit) : ContactsWatching {
    private val handler = Handler(Looper.getMainLooper())
    private val fire = Runnable { onSettled() }
    private var registered = false
    private val observer = object : ContentObserver(handler) {
        override fun onChange(selfChange: Boolean) { handler.removeCallbacks(fire); handler.postDelayed(fire, ContactsWorkSpec.OBSERVER_DEBOUNCE_MS) }
    }

    override fun start() { handler.post {
        if (registered) return@post
        try { context.contentResolver.registerContentObserver(ContactsContract.Contacts.CONTENT_URI, true, observer); registered = true }
        catch (e: SecurityException) { /* permission gone: the next reconcile stops us */ }
    } }

    override fun stop() { handler.post {
        handler.removeCallbacks(fire)
        if (registered) { context.contentResolver.unregisterContentObserver(observer); registered = false }
    } }
}
