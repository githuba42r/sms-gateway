package com.a42r.smsgateway.fcm

import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import kotlinx.coroutines.CancellationException

/** Pushes a rotated FCM token to the server. true = the server has it. */
interface FcmTokenUploader { suspend fun upload(token: String): Boolean }

/**
 * GAP (see task-16 report): the server (smsgw/api/v1_device.py, docs/api.md) has no endpoint to update a device's
 * fcm_token and the heartbeat does not accept one. Until it does, a rotated token stays pending locally.
 */
class UnsupportedTokenUploader : FcmTokenUploader {
    override suspend fun upload(token: String): Boolean { Log.w("GwFcm", "server has no fcm_token update endpoint yet; token kept pending"); return false }
}

class TokenRefreshHandler(private val state: GatewayState, private val uploader: FcmTokenUploader) {
    suspend fun onNewToken(token: String) {
        state.pendingFcmToken = token                      // persist first: survives a crash during upload
        retryPending()
    }

    suspend fun retryPending() {
        val t = state.pendingFcmToken ?: return
        try { if (uploader.upload(t) && state.pendingFcmToken == t) state.pendingFcmToken = null }
        catch (e: CancellationException) { throw e }
        catch (e: Exception) { Log.w("GwFcm", "token upload failed: ${e.javaClass.simpleName}") }
    }
}
