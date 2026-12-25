package com.a42r.smsgateway.mms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.a42r.smsgateway.work.GatewayEntryPoint
import dagger.hilt.android.EntryPointAccessors
import java.util.concurrent.Executors

/**
 * WAP_PUSH_RECEIVED for `application/vnd.wap.mms-message`: a NOTIFICATION that an MMS exists (this app is not the default app, so it is
 * never asked to store it). It only reads the PDU type, and starts the scan ladder that looks for the downloaded message in the provider.
 * It never downloads anything. Exported (the system delivers it), guarded by BROADCAST_WAP_PUSH so only the platform can send it.
 */
class MmsPushReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val data = intent.getByteArrayExtra("data")
        if (!MmsPush.shouldScan(data)) return
        val app = context.applicationContext
        val pending = goAsync()
        EXECUTOR.execute {
            try { EntryPointAccessors.fromApplication(app, GatewayEntryPoint::class.java).mmsCoordinator().onPush() }
            catch (e: Exception) { Log.w(TAG, "mms push not handled: ${e.javaClass.simpleName}") }
            finally { pending.finish() }
        }
    }

    private companion object {
        const val ACTION = "android.provider.Telephony.WAP_PUSH_RECEIVED"
        const val TAG = "GwMms"
        val EXECUTOR = Executors.newSingleThreadExecutor { r -> Thread(r, "gw-mms-push") }
    }
}
