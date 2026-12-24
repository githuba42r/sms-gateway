package com.a42r.smsgateway.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.a42r.smsgateway.work.WorkScheduler

/**
 * DEBUG BUILDS ONLY: `adb shell am broadcast -n com.a42r.smsgateway/.debug.DebugHeartbeatReceiver` enqueues the one-time
 * `heartbeat-now` work, exactly what a doorbell ping or the "Send heartbeat now" button does. It takes no extras and prints no secrets.
 */
class DebugHeartbeatReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        WorkScheduler.enqueueHeartbeatNow(context.applicationContext)
        Log.i("GwProbe", "PROBE heartbeat-now enqueued")
    }
}
