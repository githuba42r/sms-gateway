package com.a42r.smsgateway.fcm

import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/** Stub: replaced with the real doorbell handler in Task 16. */
class GatewayMessagingService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        Log.d("GwFcm", "message received keys=${message.data.keys}")
    }
}
