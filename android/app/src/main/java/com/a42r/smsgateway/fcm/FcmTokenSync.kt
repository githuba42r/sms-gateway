package com.a42r.smsgateway.fcm

import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.TokenUpdateOutcome
import kotlinx.coroutines.CancellationException

/**
 * [Insecure] (stored server URL is not https) and [Rejected] (4xx) are final: retrying cannot help. [Removed]: the server said
 * device_unknown/device_revoked and the shared handler already wiped the phone (nothing may be recorded into the cleared state).
 */
enum class TokenSyncResult { Synced, Unchanged, RetryLater, PairingInvalid, NotPaired, Rejected, Insecure, Removed }

/**
 * Keeps the server's idea of this phone's FCM token current. Firebase never calls `onNewToken` for a NAMED FirebaseApp, so
 * the only reliable way to notice rotation is to ask the SDK for the token and compare it with the one the server was last
 * told ([com.a42r.smsgateway.data.Pairing.fcmToken]). Run it on every app start, every worker run and on onNewToken.
 * The stored value changes only after the server answered 2xx, so a failed attempt is simply repeated; the PUT is idempotent.
 */
class FcmTokenSync(
    private val firebase: FirebaseBootstrap,
    private val store: PairingStore,
    private val api: GatewayApi,
    private val state: GatewayState,
) {
    /** Never throws (except cancellation): every failure maps to a [TokenSyncResult]. */
    suspend fun sync(): TokenSyncResult = try { syncInner() } catch (e: CancellationException) { throw e } catch (e: Exception) {
        Log.w(TAG, "token sync failed: ${e.javaClass.simpleName}"); TokenSyncResult.RetryLater
    }

    private suspend fun syncInner(): TokenSyncResult {
        val pairing = store.load() ?: return TokenSyncResult.NotPaired
        val token = try {
            pairing.fcm?.let { firebase.ensure(it) }          // the named app is in-memory only
            firebase.token()
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            Log.w(TAG, "could not read the FCM token: ${e.javaClass.simpleName}"); return TokenSyncResult.RetryLater
        }
        if (token.isEmpty()) return TokenSyncResult.RetryLater
        if (token == pairing.fcmToken) return TokenSyncResult.Unchanged
        val hash = hashOf(token)
        if (state.rejectedTokenHash == hash) return TokenSyncResult.Rejected      // the server already refused this exact token
        val out = try { api.updateFcmToken(token) }
        catch (e: CancellationException) { throw e }
        catch (e: com.a42r.smsgateway.net.DeviceRemovedException) { return TokenSyncResult.Removed }       // wiped already: set no flag
        catch (e: PairingInvalidException) { state.pairingInvalid = true; return TokenSyncResult.PairingInvalid }
        catch (e: NotPairedException) { return TokenSyncResult.NotPaired }
        catch (e: InsecureServerException) { Log.w(TAG, "stored server URL is not https; token not sent"); return TokenSyncResult.Insecure }
        catch (e: GatewayIoException) { return TokenSyncResult.RetryLater }
        catch (e: Exception) { Log.w(TAG, "token update failed: ${e.javaClass.simpleName}"); return TokenSyncResult.RetryLater }
        return when (out) {
            TokenUpdateOutcome.Ok -> {
                state.pairingInvalid = false; state.rejectedTokenHash = null
                // Store only after 2xx, as ONE write, and only for the pairing we synced (a concurrent re-pair is not overwritten).
                // If the write fails the next run PUTs the same token again (idempotent).
                val stored = try { store.updateFcmToken(pairing.deviceId, token) } catch (e: Exception) { false }
                if (!stored) { Log.w(TAG, "token accepted by the server but not stored; will retry"); return TokenSyncResult.RetryLater }
                state.count("fcm_token_synced"); Log.i(TAG, "FCM token updated on the server")
                TokenSyncResult.Synced
            }
            is TokenUpdateOutcome.Rejected -> {
                state.rejectedTokenHash = hash
                state.count("fcm_token_rejected"); Log.w(TAG, "server rejected the token (${out.http})"); TokenSyncResult.Rejected
            }
            TokenUpdateOutcome.RetryLater -> TokenSyncResult.RetryLater
        }
    }

    private fun hashOf(token: String): String =
        java.security.MessageDigest.getInstance("SHA-256").digest(token.toByteArray()).take(12).joinToString("") { "%02x".format(it) }

    /** Bonus path: onNewToken only fires for the default app, but if it ever fires the SDK is re-read anyway. */
    suspend fun onNewToken(@Suppress("UNUSED_PARAMETER") token: String): TokenSyncResult = sync()

    private companion object { const val TAG = "GwFcm" }
}
