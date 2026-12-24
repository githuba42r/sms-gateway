package com.a42r.smsgateway.fcm

import kotlinx.serialization.Serializable

/** Public client options of the server's Firebase project (QR `fcm` block). No secrets. */
@Serializable
data class FcmOptions(
    val projectId: String,
    val applicationId: String,
    val apiKey: String,
    val gcmSenderId: String,
)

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
 */
class FirebaseBootstrap(private val gateway: FirebaseGateway) {
    suspend fun ensure(options: FcmOptions) {
        val current = gateway.currentOptions()
        if (current == options) return
        if (current != null) release()
        gateway.initialize(options)
    }

    suspend fun token(): String = gateway.fetchToken()

    /** Drop the FCM token (best effort) and the named app. No-op when no app is live. */
    suspend fun release() {
        if (gateway.currentOptions() == null) return
        try { gateway.deleteToken() } catch (_: Exception) { /* offline: the app deletion still invalidates locally */ }
        gateway.deleteApp()
    }

    companion object { const val APP_NAME = "gw" }
}
