package com.a42r.smsgateway.data

import android.annotation.SuppressLint
import android.content.Context
import android.os.UserManager
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.io.File
import java.security.KeyStore

/** EncryptedSharedPreferences (AES-256 values, keysets wrapped by the Keystore key [alias]) behind [KeyValueStore]. */
class EncryptedPrefsKv(context: Context, name: String, alias: String) : KeyValueStore {
    private val prefs = EncryptedSharedPreferences.create(
        context, name,
        MasterKey.Builder(context, alias).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )
    override fun get(key: String): String? = prefs.getString(key, null)
    @SuppressLint("UseKtx") // KTX edit(commit = true) hides the commit() result, which put/remove must return
    override fun put(key: String, value: String) = prefs.edit().putString(key, value).commit()
    @SuppressLint("UseKtx") override fun remove(key: String) = prefs.edit().remove(key).commit()
    override fun keys(): Set<String> = prefs.all.keys.toSet()
}

/** The real [SecureBackend]: shared_prefs files + AndroidKeyStore aliases of this app. */
class AndroidSecureBackend(context: Context) : SecureBackend {
    private val app = context.applicationContext
    override fun isUserUnlocked(): Boolean = app.getSystemService(UserManager::class.java)?.isUserUnlocked != false
    override fun exists(file: String) = File(app.applicationInfo.dataDir, "shared_prefs/$file.xml").exists()
    override fun open(file: String, alias: String): KeyValueStore = EncryptedPrefsKv(app, file, alias)
    override fun deleteFile(file: String) { app.deleteSharedPreferences(file) }
    override fun deleteKey(alias: String) {
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.let { if (it.containsAlias(alias)) it.deleteEntry(alias) }
    }
}

/**
 * The encrypted, self-healing store [name] with its own master key `<name>_mk` (file `<name>_v2`). Versions before Task 40 kept
 * every store in file `<name>` under the shared default master key: that data is migrated on first open (see [SecureKv]).
 */
fun encryptedKv(context: Context, name: String, onReset: (String) -> Unit = {}): SecureKv = SecureKv(
    AndroidSecureBackend(context), SecureKv.fileFor(name), SecureKv.aliasFor(name),
    legacyFile = name, legacyAlias = MasterKey.DEFAULT_MASTER_KEY_ALIAS, onReset = onReset,
)
