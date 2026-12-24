package com.a42r.smsgateway.data

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.a42r.smsgateway.fcm.FcmOptions

/** The one pairing per install. `deviceAuth` and `pushKeyB64` are secrets. */
data class Pairing(
    val deviceId: String,
    val deviceAuth: String,
    val pushKeyB64: String,
    val serverUrl: String,
    val serverPublicKeyPem: String,
    val fcm: FcmOptions?,
)

interface PairingStore {
    var lastError: String?
    fun load(): Pairing?
    fun save(pairing: Pairing)
    fun clear()
}

/** EncryptedSharedPreferences (AES-256 values, Keystore-wrapped master key). */
class EncryptedPairingStore(context: Context) : PairingStore {
    private val prefs: SharedPreferences = EncryptedSharedPreferences.create(
        context, "gw_pairing",
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )

    override var lastError: String?
        get() = prefs.getString("last_error", null)
        set(v) { prefs.edit().apply { if (v == null) remove("last_error") else putString("last_error", v) }.apply() }

    override fun load(): Pairing? {
        val id = prefs.getString("device_id", null) ?: return null
        val fcm = prefs.getString("fcm_project", null)?.let {
            FcmOptions(it, prefs.getString("fcm_app", "")!!, prefs.getString("fcm_key", "")!!, prefs.getString("fcm_sender", "")!!)
        }
        return Pairing(
            id, prefs.getString("device_auth", "")!!, prefs.getString("push_key", "")!!,
            prefs.getString("server_url", "")!!, prefs.getString("server_pk", "")!!, fcm,
        )
    }

    override fun save(pairing: Pairing) {
        prefs.edit().clear().apply {
            putString("device_id", pairing.deviceId)
            putString("device_auth", pairing.deviceAuth)
            putString("push_key", pairing.pushKeyB64)
            putString("server_url", pairing.serverUrl)
            putString("server_pk", pairing.serverPublicKeyPem)
            pairing.fcm?.let {
                putString("fcm_project", it.projectId); putString("fcm_app", it.applicationId)
                putString("fcm_key", it.apiKey); putString("fcm_sender", it.gcmSenderId)
            }
        }.apply()
    }

    override fun clear() { prefs.edit().clear().apply() }
}
