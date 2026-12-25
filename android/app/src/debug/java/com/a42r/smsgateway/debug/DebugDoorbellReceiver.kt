package com.a42r.smsgateway.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.doorbell.DoorbellActions
import com.a42r.smsgateway.doorbell.DoorbellProcessor

/**
 * Debug probe: `adb shell am broadcast -n com.a42r.smsgateway/.debug.DebugDoorbellReceiver --es p <p> --es i <i>
 * --es key <push_key_b64> --es url <server_url>` (extras come from docs/test-vectors.json).
 * Runs the real [DoorbellProcessor] against an in-memory pairing; the "send" action only logs. No SmsManager, no network,
 * no real pairing or state is read or written. Sending twice shows de-duplication.
 */
class DebugDoorbellReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val key = intent.getStringExtra("key") ?: return
        val url = intent.getStringExtra("url") ?: return
        val store = object : PairingStore {
            override var lastError: String? = null
            override fun load() = Pairing("probe", "x", key, url, "", null)
            override fun save(pairing: Pairing) {}
            override fun clear() = true
        }
        val actions = object : DoorbellActions {
            override fun enqueueSend() { Log.i(TAG, "PROBE would enqueue SendWorker (not enqueued, nothing sent)") }
            override fun requestSync() { Log.i(TAG, "PROBE would request sync") }
            override fun requestPing() { Log.i(TAG, "PROBE would request ping") }
            override fun requestContacts() { Log.i(TAG, "PROBE would request contacts sync") }
            override fun unpair(deviceId: String) { Log.i(TAG, "PROBE would unpair (nothing wiped)") }
        }
        val r = DoorbellProcessor(store, state, actions).process(mapOf("p" to (intent.getStringExtra("p") ?: ""), "i" to (intent.getStringExtra("i") ?: "")))
        Log.i(TAG, "PROBE result=$r seenIds=${state.seenCount()} counters=${state.counters()}")
    }

    private companion object {
        const val TAG = "GwProbe"
        val state = GatewayState(MemoryKv())     // process-lifetime, in memory only
    }
}
