package com.a42r.smsgateway.data

import android.content.Context

/** Tiny synchronous key/value seam so state logic is JVM-testable. `put`/`remove` must be durable on return. */
interface KeyValueStore {
    fun get(key: String): String?
    fun put(key: String, value: String)
    fun remove(key: String)
    fun keys(): Set<String>
}

class MemoryKv : KeyValueStore {
    private val m = LinkedHashMap<String, String>()
    @Synchronized override fun get(key: String) = m[key]
    @Synchronized override fun put(key: String, value: String) { m[key] = value }
    @Synchronized override fun remove(key: String) { m.remove(key) }
    @Synchronized override fun keys(): Set<String> = m.keys.toSet()
}

/** SharedPreferences with `commit()`: the at-most-once marker must hit disk before SmsManager is called. */
class PrefsKv(context: Context, name: String) : KeyValueStore {
    private val prefs = context.getSharedPreferences(name, Context.MODE_PRIVATE)
    override fun get(key: String): String? = prefs.getString(key, null)
    override fun put(key: String, value: String) { prefs.edit().putString(key, value).commit() }
    override fun remove(key: String) { prefs.edit().remove(key).commit() }
    override fun keys(): Set<String> = prefs.all.keys.toSet()
}
