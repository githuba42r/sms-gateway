package com.a42r.smsgateway.data

import com.a42r.smsgateway.fcm.FcmOptions

/**
 * The one pairing per install. `deviceAuth` and `pushKeyB64` are secrets. [fcmToken] is the token the server was last told
 * about (registration or a successful `PUT /api/v1/device/fcm-token`); a different live token means the server must be updated.
 */
data class Pairing(
    val deviceId: String,
    val deviceAuth: String,
    val pushKeyB64: String,
    val serverUrl: String,
    val serverPublicKeyPem: String,
    val fcm: FcmOptions?,
    val fcmToken: String? = null,
)

interface PairingStore {
    var lastError: String?
    fun load(): Pairing?
    fun save(pairing: Pairing)
    fun clear()
}

/** Pairing persisted in an (encrypted, self-healing) [KeyValueStore]. `device_id` is written last: a torn save reads as unpaired. */
class EncryptedPairingStore(private val kv: KeyValueStore) : PairingStore {

    override var lastError: String?
        get() = kv.get(LAST_ERROR)
        set(v) { if (v == null) kv.remove(LAST_ERROR) else kv.put(LAST_ERROR, v) }

    override fun load(): Pairing? {
        val id = kv.get("device_id") ?: return null
        val auth = kv.get("device_auth").orEmpty()
        val url = kv.get("server_url").orEmpty()
        if (auth.isEmpty() || url.isEmpty()) return null
        val fcm = kv.get("fcm_project")?.let {
            FcmOptions(it, kv.get("fcm_app").orEmpty(), kv.get("fcm_key").orEmpty(), kv.get("fcm_sender").orEmpty())
        }
        return Pairing(id, auth, kv.get("push_key").orEmpty(), url, kv.get("server_pk").orEmpty(), fcm, kv.get("fcm_token"))
    }

    override fun save(pairing: Pairing) {
        clear()
        fun put(k: String, v: String) { if (!kv.put(k, v)) throw IllegalStateException("secure storage write failed") }
        put("device_auth", pairing.deviceAuth); put("push_key", pairing.pushKeyB64)
        put("server_url", pairing.serverUrl); put("server_pk", pairing.serverPublicKeyPem)
        pairing.fcm?.let { put("fcm_project", it.projectId); put("fcm_app", it.applicationId); put("fcm_key", it.apiKey); put("fcm_sender", it.gcmSenderId) }
        pairing.fcmToken?.let { put("fcm_token", it) }
        put("device_id", pairing.deviceId)
    }

    override fun clear() { kv.keys().forEach { kv.remove(it) } }

    companion object {
        private const val LAST_ERROR = "last_error"
        const val RESET_MESSAGE = "Secure storage on this phone was reset (the encryption key was lost, for example after a restore or a lock-screen change). Pair this phone again."
    }
}
