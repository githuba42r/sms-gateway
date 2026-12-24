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
    @Inject lateinit var heartbeatSettings: Lazy<com.a42r.smsgateway.heartbeat.HeartbeatSettings>
    @Inject lateinit var contacts: Lazy<com.a42r.smsgateway.contacts.ContactsCoordinator>
    @Inject lateinit var heartbeatStore: Lazy<com.a42r.smsgateway.heartbeat.HeartbeatStore>
    @Inject lateinit var inbound: Lazy<com.a42r.smsgateway.sms.InboundCoordinator>

    override fun onCreate() {
        super.onCreate()
        // The named FirebaseApp lives only in memory: recreate it from the stored options in
        // every process so FirebaseMessagingService can receive after a cold start.
        try {
            val pairing = store.get().load() ?: return
            pairing.fcm?.let { runBlocking { bootstrap.get().ensure(it) } }
            // Firebase never calls onNewToken for a named app: compare the live token with the registered one on every start.
            WorkScheduler.enqueueTokenSync(this)
            // Once per process: (re)assert the periodic heartbeat with the phone's interval (UPDATE keeps its timing) and report now,
            // unless a heartbeat was attempted in the last few minutes (a doorbell cold start must not double up).
            WorkScheduler.schedulePeriodicHeartbeat(this, heartbeatSettings.get().intervalS)
            contacts.get().onAppStart()          // periodic schedule + observer if READ_CONTACTS is granted; cancelled if it is not
            inbound.get().onAppStart()           // anything still in the inbound outbox (never a history upload)
            val last = heartbeatStore.get().lastAttemptMs()
            if (last == null || System.currentTimeMillis() - last > START_THROTTLE_MS) WorkScheduler.enqueueHeartbeatNow(this)
        } catch (e: Exception) {
            Log.w("GwFcm", "could not restore FirebaseApp: ${e.javaClass.simpleName}")
        }
    }

    private companion object { const val START_THROTTLE_MS = 5 * 60_000L }
}
