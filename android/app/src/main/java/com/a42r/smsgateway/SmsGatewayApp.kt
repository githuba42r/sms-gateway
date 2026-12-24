package com.a42r.smsgateway

import android.app.Application
import android.util.Log
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import dagger.hilt.android.HiltAndroidApp
import kotlinx.coroutines.runBlocking
import javax.inject.Inject

@HiltAndroidApp
class SmsGatewayApp : Application() {
    @Inject lateinit var store: PairingStore
    @Inject lateinit var bootstrap: FirebaseBootstrap

    override fun onCreate() {
        super.onCreate()
        // The named FirebaseApp lives only in memory: recreate it from the stored options in
        // every process so FirebaseMessagingService can receive after a cold start.
        try {
            store.load()?.fcm?.let { runBlocking { bootstrap.ensure(it) } }
        } catch (e: Exception) {
            Log.w("GwFcm", "could not restore FirebaseApp: ${e.javaClass.simpleName}")
        }
    }
}
