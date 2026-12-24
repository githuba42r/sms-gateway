package com.a42r.smsgateway.fcm

import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Public client options of the server's Firebase project (QR `fcm` block). No secrets. */
@Serializable
data class FcmOptions(
    val projectId: String,
    val applicationId: String,
    val apiKey: String,
    val gcmSenderId: String,
) {
    companion object {
        /** Parses the build-time default (`BuildConfig.DEFAULT_FCM_JSON`); blank or incomplete means "no default". */
        fun fromJson(json: String): FcmOptions? {
            if (json.isBlank()) return null
            val o = try { Json.parseToJsonElement(json) as? kotlinx.serialization.json.JsonObject } catch (e: Exception) { null } ?: return null
            fun s(k: String) = (o[k] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content?.takeIf { it.isNotBlank() }
            return FcmOptions(s("projectId") ?: return null, s("applicationId") ?: return null, s("apiKey") ?: return null, s("gcmSenderId") ?: return null)
        }
    }
}

/** Thin seam over the Firebase SDK so the bootstrap logic is unit-testable on the JVM. */
interface FirebaseGateway {
    /** Options of the live named app, or null if the app is not initialised in this process. */
    fun currentOptions(): FcmOptions?
    fun initialize(options: FcmOptions)
    suspend fun fetchToken(): String
    suspend fun deleteToken()
    fun deleteApp()
}

/**
 * Keeps exactly one named FirebaseApp ("gw") alive, initialised from the server-supplied
 * options. Changing options deletes the old token and app before re-initialising.
 * All operations are serialised: they read the live options and then suspend, so two callers could otherwise both
 * re-initialise ("FirebaseApp name gw already exists").
 */
class FirebaseBootstrap(private val gateway: FirebaseGateway, private val tokenDeleteTimeoutMs: Long = 5_000) {
    private val mutex = Mutex()

    suspend fun ensure(options: FcmOptions) = mutex.withLock {
        val current = gateway.currentOptions()
        if (current == options) return@withLock
        if (current != null) releaseLocked()
        gateway.initialize(options)
    }

    suspend fun token(): String = mutex.withLock { gateway.fetchToken() }

    /** Drop the FCM token (best effort) and the named app. No-op when no app is live. */
    suspend fun release() = mutex.withLock { releaseLocked() }

    private suspend fun releaseLocked() {
        if (gateway.currentOptions() == null) return
        // Network I/O: bounded, so an unpair never hangs on a dead connection; the app is deleted either way.
        try { kotlinx.coroutines.withTimeoutOrNull(tokenDeleteTimeoutMs) { gateway.deleteToken() } }
        catch (e: kotlinx.coroutines.TimeoutCancellationException) { /* bounded */ }
        catch (e: kotlinx.coroutines.CancellationException) { throw e }
        catch (_: Exception) { /* offline: the app deletion still invalidates locally */ }
        gateway.deleteApp()
    }

    companion object { const val APP_NAME = "gw" }
}
