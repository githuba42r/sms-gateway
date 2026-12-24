package com.a42r.smsgateway.fcm

import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.TokenUpdateOutcome
import kotlinx.coroutines.CancellationException

enum class TokenSyncResult { Synced, Unchanged, RetryLater, PairingInvalid, NotPaired, Rejected }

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
    suspend fun sync(): TokenSyncResult {
        val pairing = store.load() ?: return TokenSyncResult.NotPaired
        val token = try {
            pairing.fcm?.let { firebase.ensure(it) }          // the named app is in-memory only
            firebase.token()
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            Log.w(TAG, "could not read the FCM token: ${e.javaClass.simpleName}"); return TokenSyncResult.RetryLater
        }
        if (token.isEmpty()) return TokenSyncResult.RetryLater
        if (token == pairing.fcmToken) return TokenSyncResult.Unchanged
        val out = try { api.updateFcmToken(token) }
        catch (e: CancellationException) { throw e }
        catch (e: PairingInvalidException) { state.pairingInvalid = true; return TokenSyncResult.PairingInvalid }
        catch (e: NotPairedException) { return TokenSyncResult.NotPaired }
        catch (e: GatewayIoException) { return TokenSyncResult.RetryLater }
        catch (e: Exception) { Log.w(TAG, "token update failed: ${e.javaClass.simpleName}"); return TokenSyncResult.RetryLater }
        return when (out) {
            TokenUpdateOutcome.Ok -> {
                // Store only after 2xx; re-read so a concurrent pairing change is not overwritten.
                store.load()?.takeIf { it.deviceId == pairing.deviceId }?.let { store.save(it.copy(fcmToken = token)) }
                state.pairingInvalid = false
                state.count("fcm_token_synced"); Log.i(TAG, "FCM token updated on the server")
                TokenSyncResult.Synced
            }
            is TokenUpdateOutcome.Rejected -> { state.count("fcm_token_rejected"); Log.w(TAG, "server rejected the token (${out.http})"); TokenSyncResult.Rejected }
            TokenUpdateOutcome.RetryLater -> TokenSyncResult.RetryLater
        }
    }

    /** Bonus path: onNewToken only fires for the default app, but if it ever fires the SDK is re-read anyway. */
    suspend fun onNewToken(@Suppress("UNUSED_PARAMETER") token: String): TokenSyncResult = sync()

    private companion object { const val TAG = "GwFcm" }
}
