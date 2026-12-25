package com.a42r.smsgateway.data

import android.annotation.SuppressLint
import android.content.Context

/** Tiny synchronous key/value seam so state logic is JVM-testable. `put`/`remove` return false when the write was not made durable. */
interface KeyValueStore {
    fun get(key: String): String?
    fun put(key: String, value: String): Boolean
    fun remove(key: String): Boolean
    fun keys(): Set<String>
    /** False while the backing storage cannot be opened (see [SecureKv]): reads are empty and writes fail, nothing was deleted. */
    val available: Boolean get() = true
    /** True when the backing storage is already open (never triggers an open). Plain stores are always open. */
    val opened: Boolean get() = true
}

class MemoryKv : KeyValueStore {
    private val m = LinkedHashMap<String, String>()
    @Synchronized override fun get(key: String) = m[key]
    @Synchronized override fun put(key: String, value: String): Boolean { m[key] = value; return true }
    @Synchronized override fun remove(key: String): Boolean { m.remove(key); return true }
    @Synchronized override fun keys(): Set<String> = m.keys.toSet()
}

/** SharedPreferences with `commit()`: the at-most-once marker must hit disk before SmsManager is called. */
class PrefsKv(context: Context, name: String) : KeyValueStore {
    private val prefs = context.getSharedPreferences(name, Context.MODE_PRIVATE)
    override fun get(key: String): String? = prefs.getString(key, null)
    @SuppressLint("UseKtx") // KTX edit(commit = true) hides the commit() result, which put/remove must return
    override fun put(key: String, value: String): Boolean = prefs.edit().putString(key, value).commit()
    @SuppressLint("UseKtx") override fun remove(key: String): Boolean = prefs.edit().remove(key).commit()
    override fun keys(): Set<String> = prefs.all.keys.toSet()
}
