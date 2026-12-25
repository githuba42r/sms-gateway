package com.a42r.smsgateway.mms

import android.content.Context
import androidx.core.net.toUri
import android.database.ContentObserver
import android.net.Uri
import android.os.Handler
import android.os.Looper

/** A ContentObserver on `content://mms-sms/` (descendants), registered while the process lives. The coordinator debounces what it reports. */
class AndroidMmsWatcher(private val context: Context, private val onChange: () -> Unit) : MmsWatcher {
    private var observer: ContentObserver? = null

    @Synchronized override fun start() {
        if (observer != null) return
        val o = object : ContentObserver(Handler(Looper.getMainLooper())) { override fun onChange(selfChange: Boolean) { onChange() } }
        try { context.contentResolver.registerContentObserver("content://mms-sms/".toUri(), true, o); observer = o } catch (e: SecurityException) { }
    }

    @Synchronized override fun stop() {
        observer?.let { runCatching { context.contentResolver.unregisterContentObserver(it) } }
        observer = null
    }
}
