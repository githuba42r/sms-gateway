package com.a42r.smsgateway.data

import android.util.Log

/**
 * Wraps a store whose creation or use can fail permanently (EncryptedSharedPreferences after a restore, a lost or
 * rotated Keystore master key: AEADBadTagException, KeyStoreException, GeneralSecurityException ...).
 *
 * The store is created lazily (never in an injection constructor, so a broken keystore cannot crash-loop Application.onCreate
 * or the FCM service process). On a failure it is reset (files and key deleted via [reset]) and recreated empty: the app
 * becomes UNPAIRED, which the user can fix by pairing again. If even that fails the store reports empty reads and failed
 * writes forever instead of throwing.
 */
class RecoveringKv(
    private val create: () -> KeyValueStore,
    private val reset: () -> Unit,
    private val onRecovered: (KeyValueStore) -> Unit = {},
) : KeyValueStore {
    private val lock = Any()
    private var delegate: KeyValueStore? = null
    private var broken = false
    var recoveries = 0
        private set

    private fun open(): KeyValueStore? {
        delegate?.let { return it }
        if (broken) return null
        return try { create().also { delegate = it } } catch (e: Exception) { recover("create", e) }
    }

    private fun recover(where: String, e: Exception): KeyValueStore? {
        Log.w(TAG, "secure storage failed ($where: ${e.javaClass.simpleName}); resetting, the app becomes unpaired")
        delegate = null
        try { reset() } catch (r: Exception) { Log.w(TAG, "reset failed: ${r.javaClass.simpleName}") }
        recoveries++
        return try {
            create().also { delegate = it; try { onRecovered(it) } catch (_: Exception) {} }
        } catch (e2: Exception) {
            Log.e(TAG, "secure storage unusable after reset: ${e2.javaClass.simpleName}")
            broken = true; null
        }
    }

    private fun <T> op(onBroken: T, f: (KeyValueStore) -> T): T = synchronized(lock) {
        val kv = open() ?: return onBroken
        try { f(kv) } catch (e: Exception) {
            val fresh = recover("use", e) ?: return onBroken
            try { f(fresh) } catch (e2: Exception) { onBroken }
        }
    }

    override fun get(key: String): String? = op(null) { it.get(key) }
    override fun put(key: String, value: String): Boolean = op(false) { it.put(key, value) }
    override fun remove(key: String): Boolean = op(false) { it.remove(key) }
    override fun keys(): Set<String> = op(emptySet()) { it.keys() }

    private companion object { const val TAG = "GwSecure" }
}
