package com.a42r.smsgateway.data

import com.a42r.smsgateway.fcm.FcmOptions
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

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
    /** Masked account label from the server (`account.display`), shown on the Server & pairing page. Not a secret. */
    val accountDisplay: String? = null,
    /** The owner account as `GET /api/v1/device/account` answered (unmasked: personal data, so only in this encrypted blob). */
    val account: AccountInfo? = null,
    /** When [account] was fetched (wall clock ms): refreshed when older than a day. */
    val accountAtMs: Long? = null,
    /** Set only on the object returned by a pairing that re-used an existing server row; never stored. */
    val repaired: Boolean = false,
)

/** The paired device's own owner account. Never logged. [email] null = the account has none. */
data class AccountInfo(val accountId: String, val email: String?, val username: String?)

interface PairingStore {
    var lastError: String?
    fun load(): Pairing?
    /** Replaces the pairing in ONE write: a concurrent reader sees the old or the new pairing, never none; a failed write keeps the old one. */
    fun save(pairing: Pairing)
    /** True when the pairing is gone for certain (false: the write failed, so the pairing may still be stored). */
    fun clear(): Boolean
    /** Records the token the server now has, for the pairing of [deviceId] only (false if not paired to it or the write failed). One write. */
    fun updateFcmToken(deviceId: String, token: String): Boolean {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        return runCatching { save(p.copy(fcmToken = token)) }.isSuccess
    }
    /** Stores the masked account label for the pairing of [deviceId] only, in one write (false if not paired to it or the write failed). */
    fun updateAccountDisplay(deviceId: String, display: String): Boolean {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        if (p.accountDisplay == display) return true
        return runCatching { save(p.copy(accountDisplay = display)) }.isSuccess
    }
    /** Caches the owner account for the pairing of [deviceId] only, in one write (false if not paired to it or the write failed). */
    fun updateAccount(deviceId: String, account: AccountInfo, atMs: Long): Boolean {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        return runCatching { save(p.copy(account = account, accountAtMs = atMs)) }.isSuccess
    }
    /** False while secure storage cannot be opened (nothing was deleted; the app must not treat this as "unpaired" and re-pair). */
    val available: Boolean get() = true
    /** True once the backing store was opened in this process (cheap, never opens it): see [PairedDeviceId.resolve]. */
    val opened: Boolean get() = true
}

/**
 * Pairing persisted in an encrypted [KeyValueStore] as ONE serialized blob under [BLOB]. Versions before Task 40 wrote one key per
 * field (device_id last); that layout is still read and is replaced by the blob on the next write.
 */
class EncryptedPairingStore(private val kv: KeyValueStore) : PairingStore {
    private val lock = Any()
    private val json = Json { ignoreUnknownKeys = true }

    override var lastError: String?
        get() = kv.get(LAST_ERROR)
        set(v) { if (v == null) kv.remove(LAST_ERROR) else kv.put(LAST_ERROR, v) }

    override val available: Boolean get() = kv.available
    override val opened: Boolean get() = kv.opened

    override fun load(): Pairing? {
        kv.get(BLOB)?.let { b -> return runCatching { json.decodeFromString(Stored.serializer(), b).toPairing() }.getOrNull() }
        return loadLegacy()
    }

    private fun loadLegacy(): Pairing? {
        val id = kv.get("device_id") ?: return null
        val auth = kv.get("device_auth").orEmpty()
        val url = kv.get("server_url").orEmpty()
        if (auth.isEmpty() || url.isEmpty()) return null
        val fcm = kv.get("fcm_project")?.let {
            FcmOptions(it, kv.get("fcm_app").orEmpty(), kv.get("fcm_key").orEmpty(), kv.get("fcm_sender").orEmpty())
        }
        return Pairing(id, auth, kv.get("push_key").orEmpty(), url, kv.get("server_pk").orEmpty(), fcm, kv.get("fcm_token"))
    }

    override fun save(pairing: Pairing) = synchronized(lock) {
        if (!kv.put(BLOB, json.encodeToString(Stored.serializer(), Stored.of(pairing)))) throw IllegalStateException("secure storage write failed")
        LEGACY_KEYS.forEach { if (kv.get(it) != null) kv.remove(it) }      // best effort: the blob wins over leftovers
    }

    override fun updateFcmToken(deviceId: String, token: String): Boolean = synchronized(lock) {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        try { save(p.copy(fcmToken = token)); true } catch (e: Exception) { false }
    }

    override fun updateAccount(deviceId: String, account: AccountInfo, atMs: Long): Boolean = synchronized(lock) {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        try { save(p.copy(account = account, accountAtMs = atMs)); true } catch (e: Exception) { false }
    }

    override fun updateAccountDisplay(deviceId: String, display: String): Boolean = synchronized(lock) {
        val p = load()?.takeIf { it.deviceId == deviceId } ?: return false
        if (p.accountDisplay == display) return true
        try { save(p.copy(accountDisplay = display)); true } catch (e: Exception) { false }
    }

    /** The blob goes first: one write makes the phone unpaired, whatever happens to the rest. */
    override fun clear(): Boolean = synchronized(lock) {
        val blobGone = kv.remove(BLOB)
        kv.keys().forEach { kv.remove(it) }
        blobGone && kv.get(BLOB) == null && loadLegacy() == null
    }

    @Serializable
    private data class Stored(
        val deviceId: String, val deviceAuth: String, val pushKeyB64: String, val serverUrl: String, val serverPublicKeyPem: String,
        val fcmProjectId: String? = null, val fcmApplicationId: String? = null, val fcmApiKey: String? = null, val fcmSenderId: String? = null,
        val fcmToken: String? = null, val accountDisplay: String? = null,
        val accountId: String? = null, val accountEmail: String? = null, val accountUsername: String? = null, val accountAtMs: Long? = null,
    ) {
        fun toPairing(): Pairing? {
            if (deviceId.isEmpty() || deviceAuth.isEmpty() || serverUrl.isEmpty()) return null
            val fcm = fcmProjectId?.let { FcmOptions(it, fcmApplicationId.orEmpty(), fcmApiKey.orEmpty(), fcmSenderId.orEmpty()) }
            val account = accountId?.let { AccountInfo(it, accountEmail, accountUsername) }
            return Pairing(deviceId, deviceAuth, pushKeyB64, serverUrl, serverPublicKeyPem, fcm, fcmToken, accountDisplay, account, account?.let { accountAtMs })
        }
        companion object {
            fun of(p: Pairing) = Stored(p.deviceId, p.deviceAuth, p.pushKeyB64, p.serverUrl, p.serverPublicKeyPem,
                p.fcm?.projectId, p.fcm?.applicationId, p.fcm?.apiKey, p.fcm?.gcmSenderId, p.fcmToken, p.accountDisplay,
                p.account?.accountId, p.account?.email, p.account?.username, p.accountAtMs)
        }
    }

    companion object {
        private const val LAST_ERROR = "last_error"
        const val BLOB = "pairing"
        private val LEGACY_KEYS = listOf("device_id", "device_auth", "push_key", "server_url", "server_pk", "fcm_project", "fcm_app", "fcm_key", "fcm_sender", "fcm_token")
    }
}
