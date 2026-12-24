package com.a42r.smsgateway.ui

import androidx.lifecycle.ViewModel
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.heartbeat.DeviceSources
import com.a42r.smsgateway.heartbeat.HeartbeatCollector
import com.a42r.smsgateway.heartbeat.HeartbeatResult
import com.a42r.smsgateway.heartbeat.HeartbeatSettings
import com.a42r.smsgateway.heartbeat.HeartbeatStore
import com.a42r.smsgateway.heartbeat.LocalStatus
import com.a42r.smsgateway.heartbeat.SentSnapshot
import com.a42r.smsgateway.work.WorkScheduler
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import javax.inject.Inject

data class HeartbeatUi(
    val intervalS: Int, val last: HeartbeatResult?, val sent: SentSnapshot?, val local: LocalStatus,
    val batteryUnrestricted: Boolean,
    val lastOkMs: Long? = null,
)

/** Heartbeat settings/status for the main screen and the settings pages, and the data the setup checklist needs from the system. */
@HiltViewModel
class HeartbeatViewModel @Inject constructor(
    private val settings: HeartbeatSettings,
    private val store: HeartbeatStore,
    private val collector: HeartbeatCollector,
    private val sources: DeviceSources,
    private val gw: GatewayState,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    private val _ui = MutableStateFlow(read())
    val ui: StateFlow<HeartbeatUi> = _ui.asStateFlow()

    private fun read() = HeartbeatUi(settings.intervalS, store.lastResult(), store.lastSent(), collector.local(),
        sources.ignoringBatteryOptimizations() && !sources.backgroundRestricted(), store.lastOkMs())

    /** onResume and after the user acts. */
    fun refresh() { _ui.value = read() }

    fun setInterval(s: Int) { settings.intervalS = s; refresh() }

    fun sendNow() { WorkScheduler.enqueueHeartbeatNow(context); refresh() }

    fun permissionAsked(name: String) = if (name == "sms") gw.smsPermissionAsked else gw.permissionAsked(name)
    fun markPermissionAsked(name: String) { if (name == "sms") gw.smsPermissionAsked = true else gw.markPermissionAsked(name) }

    /** True exactly once per pairing: the caller then opens the setup checklist. */
    fun consumeAutoSetup(): Boolean { if (gw.setupAutoShown) return false; gw.setupAutoShown = true; return true }
}
