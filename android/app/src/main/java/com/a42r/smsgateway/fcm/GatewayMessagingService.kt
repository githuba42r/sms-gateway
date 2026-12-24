package com.a42r.smsgateway.fcm

import android.util.Log
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.work.WorkScheduler
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject

/**
 * Thin shell over [DoorbellProcessor] (decrypt, server check, de-dup, dispatch). The named FirebaseApp is re-created in
 * [com.a42r.smsgateway.SmsGatewayApp.onCreate] before this service can run in a fresh process.
 */
@AndroidEntryPoint
class GatewayMessagingService : FirebaseMessagingService() {
    @Inject lateinit var processor: DoorbellProcessor

    override fun onMessageReceived(message: RemoteMessage) {
        // Never log the payload, only the key names.
        Log.d(TAG, "FCM data message keys=${message.data.keys} prio=${message.priority}/${message.originalPriority}")
        // A cold start for this message: the named app and the pairing are restored on the start-up thread; wait for it (bounded).
        if (!com.a42r.smsgateway.SmsGatewayApp.awaitStartup(STARTUP_WAIT_MS)) Log.w(TAG, "start-up still running; handling the message anyway")
        try { processor.process(message.data, message.from) } catch (e: Exception) { Log.w(TAG, "doorbell handling failed: ${e.javaClass.simpleName}") }
    }

    /** Never fires for the named app (verified), kept as a bonus: the token sync re-reads the SDK token itself. */
    override fun onNewToken(token: String) {
        Log.i(TAG, "FCM onNewToken")
        try { WorkScheduler.enqueueTokenSync(applicationContext) } catch (e: Exception) { Log.w(TAG, "token sync not scheduled: ${e.javaClass.simpleName}") }
    }

    private companion object { const val TAG = "GwFcm"; const val STARTUP_WAIT_MS = 8_000L }
}
