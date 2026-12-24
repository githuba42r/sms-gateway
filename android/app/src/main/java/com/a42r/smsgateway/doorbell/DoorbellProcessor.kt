package com.a42r.smsgateway.doorbell

import android.util.Log
import com.a42r.smsgateway.crypto.DoorbellCrypto
import com.a42r.smsgateway.crypto.DoorbellException
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.PairingStore
import java.util.Base64

/** What a valid doorbell triggers. */
interface DoorbellActions {
    fun enqueueSend()
    fun requestSync()      // Task 17
    fun requestPing()      // Task 18
}

sealed interface DoorbellResult {
    data class Accepted(val type: String) : DoorbellResult
    data class Ignored(val reason: String) : DoorbellResult
}

/**
 * The testable core of GatewayMessagingService: decrypt with the paired push_key, require the paired server's URL,
 * de-duplicate by push_id, then dispatch. Every failure is a silent drop with a counter and a content-free debug log.
 */
class DoorbellProcessor(private val store: PairingStore, private val state: GatewayState, private val actions: DoorbellActions) {

    fun process(data: Map<String, String>): DoorbellResult {
        val pairing = store.load() ?: return drop("not_paired")
        val p = data["p"]; val i = data["i"]
        if (p == null || i == null) return drop("missing_fields")
        val key = decodeKey(pairing.pushKeyB64) ?: return drop("bad_key")
        val bell = try { DoorbellCrypto.open(key, p, i) } catch (e: DoorbellException) { return drop(e.reason) }
        if (bell.serverUrl.trimEnd('/') != pairing.serverUrl.trimEnd('/')) return drop("wrong_server")
        if (!state.markSeen(bell.pushId)) return drop("duplicate")
        state.touchDoorbell()
        when (bell.type) {
            "send" -> actions.enqueueSend()
            "sync" -> actions.requestSync()
            "ping" -> actions.requestPing()
        }
        Log.d(TAG, "doorbell accepted type=${bell.type}")
        return DoorbellResult.Accepted(bell.type)
    }

    private fun drop(reason: String): DoorbellResult.Ignored {
        state.count("doorbell_$reason")
        Log.d(TAG, "doorbell dropped: $reason")
        return DoorbellResult.Ignored(reason)
    }

    private fun decodeKey(b64: String): ByteArray? = try { Base64.getDecoder().decode(b64) } catch (e: IllegalArgumentException) {
        try { Base64.getUrlDecoder().decode(b64) } catch (e2: IllegalArgumentException) { null }
    }

    private companion object { const val TAG = "GwDoorbell" }
}
