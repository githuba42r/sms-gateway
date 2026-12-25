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
    @Inject lateinit var contactsApply: Lazy<com.a42r.smsgateway.contacts.ContactsApplyTrigger>
    @Inject lateinit var mms: Lazy<com.a42r.smsgateway.mms.MmsCoordinator>

    @Inject lateinit var gwState: Lazy<com.a42r.smsgateway.data.GatewayState>

    /**
     * Nothing slow on the main thread: opening the Keystore-backed store, bringing up the named FirebaseApp and the WorkManager
     * look-ups run on one background thread. A cold start for SMS_RECEIVED never waits for it (the receiver works on its own thread
     * and reads the store itself); a cold start for an FCM message waits for it in [GatewayMessagingService] (bounded), because the
     * doorbell needs the named app the same way the old synchronous start provided it.
     */
    override fun onCreate() {
        super.onCreate()
        Thread({ try { start() } finally { startup.countDown() } }, "gw-start").start()
    }

    private fun start() {
        // The named FirebaseApp lives only in memory: recreate it from the stored options in
        // every process so FirebaseMessagingService can receive after a cold start.
        try {
            runCatching { com.a42r.smsgateway.data.PairedDeviceId.mirror(store.get(), gwState.get()) }
            val pairing = store.get().load() ?: return
            pairing.fcm?.let { runBlocking { bootstrap.get().ensure(it) } }
            // Firebase never calls onNewToken for a named app: compare the live token with the registered one on every start.
            WorkScheduler.enqueueTokenSync(this)
            // Once per process: (re)assert the periodic heartbeat with the phone's interval (UPDATE keeps its timing) and report now,
            // unless a heartbeat was attempted in the last few minutes (a doorbell cold start must not double up).
            WorkScheduler.schedulePeriodicHeartbeat(this, heartbeatSettings.get().intervalS)
            contacts.get().onAppStart()          // periodic schedule + observer if READ_CONTACTS is granted; cancelled if it is not
            contactsApply.get().onAppStart()     // one cheap check for web contact edits whose doorbell was missed (at most every 10 minutes)
            inbound.get().onAppStart()           // anything still in the inbound outbox (never a history upload)
            mms.get().onAppStart()               // MMS: observe the provider, scan once, upload what is queued
            val last = heartbeatStore.get().lastAttemptMs()
            if (last == null || System.currentTimeMillis() - last > START_THROTTLE_MS) WorkScheduler.enqueueHeartbeatNow(this)
        } catch (e: Exception) {
            Log.w("GwFcm", "could not restore FirebaseApp: ${e.javaClass.simpleName}")
        }
    }

    companion object {
        private const val START_THROTTLE_MS = 5 * 60_000L
        private val startup = java.util.concurrent.CountDownLatch(1)

        /** Blocks (off the main thread only) until the background start-up finished, at most [timeoutMs]. False on timeout. */
        fun awaitStartup(timeoutMs: Long): Boolean = startup.await(timeoutMs, java.util.concurrent.TimeUnit.MILLISECONDS)
    }
}
