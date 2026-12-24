package com.a42r.smsgateway.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.fcm.FcmTokenSync
import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.heartbeat.HeartbeatRunner
import com.a42r.smsgateway.heartbeat.HeartbeatStore
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import javax.inject.Inject

data class VerifyUi(val running: Boolean = false, val checks: List<VerifyCheck>? = null, val atMs: Long? = null)

/**
 * "Ping and verify": one token sync plus one heartbeat run right now (the same code the background work uses), then the four checks.
 * It only reads and records status; only the server's exact device_unknown/device_revoked answer (or the Unpair button) wipes; any other 401 or a network error never does.
 */
@HiltViewModel
class VerifyViewModel @Inject constructor(
    private val tokenSync: FcmTokenSync,
    private val heartbeat: HeartbeatRunner,
    private val store: HeartbeatStore,
    private val gw: com.a42r.smsgateway.data.GatewayState,
) : ViewModel() {
    private val _ui = MutableStateFlow(VerifyUi())
    val ui: StateFlow<VerifyUi> = _ui.asStateFlow()

    fun verify(onDone: () -> Unit) {
        if (_ui.value.running) return
        _ui.value = VerifyUi(running = true)
        viewModelScope.launch {
            val started = System.currentTimeMillis()
            val token = try { tokenSync.sync() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { TokenSyncResult.RetryLater }
            // The same token answer is reused: no second sync.
            try { heartbeat.run(0, synced = token) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { /* recorded as no result below */ }
            val hb = store.lastResult()?.takeIf { it.timeMs >= started }
            _ui.value = VerifyUi(false, PairingVerify.build(token, hb, store.clockSkewSince(started).takeIf { hb != null }, removed = gw.removedFromServer), System.currentTimeMillis())
            onDone()
        }
    }
}
