package com.a42r.smsgateway

import android.app.Application
import android.util.Log
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.work.WorkScheduler
import dagger.Lazy
import dagger.hilt.android.HiltAndroidApp
import kotlinx.coroutines.runBlocking
import javax.inject.Inject

@HiltAndroidApp
class SmsGatewayApp : Application() {
    // Lazy: nothing touches the (self-healing) encrypted store until it is used below, inside try/catch.
    @Inject lateinit var store: Lazy<PairingStore>
    @Inject lateinit var bootstrap: Lazy<FirebaseBootstrap>

    override fun onCreate() {
        super.onCreate()
        // The named FirebaseApp lives only in memory: recreate it from the stored options in
        // every process so FirebaseMessagingService can receive after a cold start.
        try {
            val pairing = store.get().load() ?: return
            pairing.fcm?.let { runBlocking { bootstrap.get().ensure(it) } }
            // Firebase never calls onNewToken for a named app: compare the live token with the registered one on every start.
            WorkScheduler.enqueueTokenSync(this)
        } catch (e: Exception) {
            Log.w("GwFcm", "could not restore FirebaseApp: ${e.javaClass.simpleName}")
        }
    }
}
