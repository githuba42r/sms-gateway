package com.a42r.smsgateway.fcm

import android.util.Log
import com.a42r.smsgateway.data.DoorbellInbox
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject

/**
 * Stub for Task 16: records that a data message arrived and parks its payload.
 * The named FirebaseApp is re-created in [com.a42r.smsgateway.SmsGatewayApp.onCreate]
 * before this service can run in a fresh process.
 */
@AndroidEntryPoint
class GatewayMessagingService : FirebaseMessagingService() {
    @Inject lateinit var inbox: DoorbellInbox

    override fun onMessageReceived(message: RemoteMessage) {
        Log.i(TAG, "FCM message received from=${message.from} id=${message.messageId} keys=${message.data.keys} " +
            "priority=${message.priority}/${message.originalPriority}")
        inbox.append(message.data)
    }

    override fun onNewToken(token: String) {
        Log.i(TAG, "FCM onNewToken ${token.take(8)}…")
        inbox.pendingToken = token       // Task 17 pushes this to the server
    }

    private companion object { const val TAG = "GwFcm" }
}
