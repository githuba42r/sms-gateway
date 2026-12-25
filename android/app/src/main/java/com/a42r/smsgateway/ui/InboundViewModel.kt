package com.a42r.smsgateway.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.sms.InboundCoordinator
import com.a42r.smsgateway.sms.InboundOutbox
import com.a42r.smsgateway.sms.InboundStatusStore
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import javax.inject.Inject

/** The Messages and history page. The outbox count is read on the IO dispatcher (Room never runs on the main thread). */
@HiltViewModel
class InboundViewModel @Inject constructor(
    private val outbox: InboundOutbox,
    private val status: InboundStatusStore,
    private val coordinator: InboundCoordinator,
    private val mmsSettings: com.a42r.smsgateway.mms.MmsSettings,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    private val _ui = MutableStateFlow(snapshot(0))
    val ui: StateFlow<InboundUi> = _ui.asStateFlow()

    private val _mms = MutableStateFlow(mmsUi())
    val mms: StateFlow<MmsUi> = _mms.asStateFlow()

    init { refresh() }

    private fun mmsUi() = MmsUi(
        receiving = granted(Manifest.permission.READ_SMS), sendBeta = mmsSettings.sendEnabled,
        canSend = granted(Manifest.permission.SEND_SMS), historyWifiOnly = mmsSettings.historyWifiOnly,
    )

    /** "MMS sending (Beta)". Switching it re-sends the heartbeat so the server learns the `mms_send` capability soon. */
    fun setMmsSend(on: Boolean) { mmsSettings.sendEnabled = on; _mms.value = mmsUi() }
    fun setMmsHistoryWifiOnly(on: Boolean) { mmsSettings.historyWifiOnly = on; _mms.value = mmsUi() }

    private fun granted(p: String) = ContextCompat.checkSelfPermission(context, p) == PackageManager.PERMISSION_GRANTED

    private fun snapshot(pending: Int) = InboundUi(granted(Manifest.permission.RECEIVE_SMS), granted(Manifest.permission.READ_SMS),
        pending, status.lastUpload(), status.parkedTotal, status.droppedUnseen, status.historyProgress(), status.historyResult())

    fun refresh() {
        viewModelScope.launch {
            val n = withContext(Dispatchers.IO) { runCatching { outbox.count() }.getOrDefault(0) }
            _ui.value = snapshot(n); _mms.value = mmsUi()
        }
    }

    /** "Upload existing messages". False = nothing queued (no READ_SMS, not paired). */
    fun uploadExisting(days: Int): Boolean = coordinator.uploadExisting(days).also { refresh() }

    fun cancelHistory() { coordinator.cancelHistory(); refresh() }

    fun dismissDropped() { status.dismissDropped(); refresh() }
}

/** What the Messages page shows about MMS. [receiving]: READ_SMS is granted (the provider is where MMS are read from). */
data class MmsUi(val receiving: Boolean, val sendBeta: Boolean, val canSend: Boolean, val historyWifiOnly: Boolean)
