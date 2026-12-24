package com.a42r.smsgateway.data

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.security.KeyStore

/** EncryptedSharedPreferences (AES-256 values, Keystore-wrapped master key) behind [KeyValueStore]. */
class EncryptedPrefsKv(context: Context, name: String) : KeyValueStore {
    private val prefs = EncryptedSharedPreferences.create(
        context, name,
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )
    override fun get(key: String): String? = prefs.getString(key, null)
    override fun put(key: String, value: String) = prefs.edit().putString(key, value).commit()
    override fun remove(key: String) = prefs.edit().remove(key).commit()
    override fun keys(): Set<String> = prefs.all.keys.toSet()
}

/** Lazily created, self-healing encrypted store named [name]. Never throws. */
fun encryptedKv(context: Context, name: String, onRecovered: (KeyValueStore) -> Unit = {}): KeyValueStore {
    val app = context.applicationContext
    return RecoveringKv(
        create = { EncryptedPrefsKv(app, name) },
        reset = {
            // Tink keysets live inside the prefs file, so deleting the file drops them too; the master key goes with it.
            app.deleteSharedPreferences(name)
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.let { ks ->
                if (ks.containsAlias(MasterKey.DEFAULT_MASTER_KEY_ALIAS)) ks.deleteEntry(MasterKey.DEFAULT_MASTER_KEY_ALIAS)
            }
        },
        onRecovered = onRecovered,
    )
}
