package com.a42r.smsgateway.ui

import androidx.lifecycle.ViewModel
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.heartbeat.DeviceSources
import com.a42r.smsgateway.heartbeat.HeartbeatCollector
import com.a42r.smsgateway.heartbeat.HeartbeatResult
import com.a42r.smsgateway.heartbeat.HeartbeatSettings
import com.a42r.smsgateway.heartbeat.HeartbeatStore
import com.a42r.smsgateway.heartbeat.LocalStatus
import com.a42r.smsgateway.heartbeat.NetworkKind
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import com.a42r.smsgateway.heartbeat.SentSnapshot
import com.a42r.smsgateway.work.WorkScheduler
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import android.content.Context
import kotlinx.coroutines.flow.StateFlow
import javax.inject.Inject

data class HeartbeatUi(
    val intervalS: Int, val last: HeartbeatResult?, val sent: SentSnapshot?, val local: LocalStatus,
    val batteryUnrestricted: Boolean,
    val lastOkMs: Long? = null,
    val contacts: ContactsStatus = ContactsStatus.Off,
    val contactsGranted: Boolean = false,
    val contactEdits: ContactEditsStatus = ContactEditsStatus.Off,
) {
    companion object {
        /** Shown until the first read on IO finishes. */
        val EMPTY = HeartbeatUi(HeartbeatSettings.DEFAULT_S, null, null, LocalStatus(null, null, NetworkKind.None), batteryUnrestricted = false)
    }
}

/** Heartbeat settings/status for the main screen and the settings pages, and the data the setup checklist needs from the system. */
@HiltViewModel
class HeartbeatViewModel @Inject constructor(
    private val settings: HeartbeatSettings,
    private val store: HeartbeatStore,
    private val collector: HeartbeatCollector,
    private val sources: DeviceSources,
    private val gw: GatewayState,
    private val contactsReader: com.a42r.smsgateway.contacts.ContactsReader,
    private val contactsStore: com.a42r.smsgateway.contacts.ContactsSyncStore,
    private val contactsCoordinator: com.a42r.smsgateway.contacts.ContactsCoordinator,
    private val contactsApplyStore: com.a42r.smsgateway.contacts.ContactsApplyStore,
    private val mmsCoordinator: com.a42r.smsgateway.mms.MmsCoordinator,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    // Plain prefs, the encrypted contacts stores and system services are read on IO (never on the main thread): the first frame shows
    // the empty state below for a moment. Refreshes (init, onResume, user actions) are ordered.
    private val async = AsyncState(HeartbeatUi.EMPTY, viewModelScope, before = { contactsCoordinator.reconcilePermission(); mmsCoordinator.reconcile() }, load = { read() })
    val ui: StateFlow<HeartbeatUi> = async.state

    init { async.refresh() }

    private fun read() = HeartbeatUi(settings.intervalS, store.lastResult(), store.lastSent(), collector.local(),
        sources.ignoringBatteryOptimizations() && !sources.backgroundRestricted(), store.lastOkMs(),
        contactsReader.canRead().let { g -> ContactsStatus.of(g, gw.permissionAsked("contacts"), contactsStore.lastResult(), contactsStore.lastOk()) },
        contactsReader.canRead(),
        ContactEditsStatus.of(context.checkSelfPermission(android.Manifest.permission.WRITE_CONTACTS) == android.content.pm.PackageManager.PERMISSION_GRANTED,
            contactsReader.canRead(), contactsApplyStore.status()))

    /** onResume and after the user acts. A changed READ_CONTACTS state (granted or revoked in App info) starts or stops contacts sync. */
    fun refresh() = async.refresh()

    fun setInterval(s: Int) { viewModelScope.launch(Dispatchers.IO) { settings.intervalS = s; async.refresh() } }     // a prefs commit: off the main thread

    fun sendNow() { WorkScheduler.enqueueHeartbeatNow(context); refresh() }

    /** The Sync contacts now button. False when the permission is missing. */
    fun syncContactsNow(): Boolean = contactsCoordinator.syncNow().also { refresh() }

    fun permissionAsked(name: String) = if (name == "sms") gw.smsPermissionAsked else gw.permissionAsked(name)
    fun markPermissionAsked(name: String) { if (name == "sms") gw.smsPermissionAsked = true else gw.markPermissionAsked(name) }

    /** True exactly once per pairing: the caller then opens the setup checklist. */
    fun consumeAutoSetup(): Boolean { if (gw.setupAutoShown) return false; gw.setupAutoShown = true; return true }
}
