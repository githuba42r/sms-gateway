package com.a42r.smsgateway.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.R
import com.a42r.smsgateway.auth.ApprovalActivity
import com.a42r.smsgateway.auth.ApprovalPhase
import com.a42r.smsgateway.auth.ApprovalViewModel
import com.a42r.smsgateway.auth.AuthChoice
import com.a42r.smsgateway.auth.AuthRequestStore
import com.a42r.smsgateway.auth.FingerprintSettingPolicy
import com.a42r.smsgateway.auth.PendingAuthSync
import com.a42r.smsgateway.auth.PhoneAuthSettings
import com.a42r.smsgateway.auth.ScreenLock
import com.a42r.smsgateway.auth.StoredAuth
import com.a42r.smsgateway.auth.rememberUserVerification
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import javax.inject.Inject

// ---- the approval screen ---------------------------------------------------------------------------------------------

/**
 * Renders [vm] (null = the intent had no valid request id). Three large number buttons, each announced as "Number 47" (the same
 * pattern for all three, so the description never tells which is right), then Deny and It wasn't me (icon + text).
 */
@Composable
fun ApprovalScreen(vm: ApprovalViewModel?, host: String?, account: String?, onClose: () -> Unit) {
    val ui = vm?.ui?.collectAsState()?.value
    val phase = ui?.phase ?: ApprovalPhase.NotValid
    var promptInFlight by rememberSaveable { mutableStateOf(false) }
    val verify = rememberUserVerification(stringResource(R.string.signin_prompt_title), stringResource(R.string.signin_prompt_subtitle)) { ok ->
        promptInFlight = false; vm?.onVerified(ok)
    }
    LaunchedEffect(phase) {
        if (phase == ApprovalPhase.Prompting && !promptInFlight) { promptInFlight = true; verify() }
        if (phase != ApprovalPhase.Prompting) promptInFlight = false
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(stringResource(R.string.signin_title), style = MaterialTheme.typography.headlineMedium, modifier = Modifier.semantics { heading() })
        host?.let { Text(stringResource(R.string.signin_server, it), style = MaterialTheme.typography.bodyLarge, modifier = Modifier.testTag("signin_server")) }
        account?.let { Text(stringResource(R.string.signin_account, it), style = MaterialTheme.typography.bodyMedium) }
        ui?.maskedMobile?.let { Text(stringResource(R.string.signin_mobile, it), style = MaterialTheme.typography.bodyMedium) }
        ui?.takeIf { it.requestTs > 0 }?.let { Text(stringResource(R.string.signin_requested_at, java.text.DateFormat.getTimeInstance().format(java.util.Date(it.requestTs * 1000))), style = MaterialTheme.typography.bodyMedium) }
        ui?.requester?.let { r ->
            val who = when (r.client) {
                "extension" -> r.label?.let { stringResource(R.string.signin_requester_extension_label, it) } ?: stringResource(R.string.signin_requester_extension)
                "web" -> stringResource(R.string.signin_requester_web)
                else -> null
            }
            val line = listOfNotNull(who, r.ua, r.ip).joinToString(" · ")
            if (line.isNotEmpty()) Text(line, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.testTag("signin_requester"))
        }
        if (phase.open || phase == ApprovalPhase.Sending || phase == ApprovalPhase.Offline) {
            val left = ui?.secondsLeft ?: 0
            Text(stringResource(R.string.signin_countdown, (left / 60).toInt(), (left % 60).toInt()), style = MaterialTheme.typography.titleMedium, modifier = Modifier.testTag("signin_countdown"))
        }
        when (phase) {
            ApprovalPhase.Choose, ApprovalPhase.NoScreenLock, ApprovalPhase.RateLimited, ApprovalPhase.Prompting -> {
                Text(stringResource(R.string.signin_question), style = MaterialTheme.typography.titleLarge)
                Text(stringResource(R.string.signin_only_now), style = MaterialTheme.typography.bodySmall)
                NumberButtons(ui?.choices.orEmpty(), enabled = phase != ApprovalPhase.Prompting) { vm?.onChoose(it) }
                if (phase == ApprovalPhase.NoScreenLock) Notice(stringResource(R.string.signin_no_lock), error = true)
                if (phase == ApprovalPhase.RateLimited) Notice(stringResource(R.string.signin_rate_limited), error = true)
                if (phase == ApprovalPhase.Prompting) Text(stringResource(R.string.signin_prompting))
                DenyButtons(enabled = phase != ApprovalPhase.Prompting, onDeny = { vm?.onDeny(AuthChoice.DECLINED) }, onNotMe = { vm?.onDeny(AuthChoice.NOT_ME) })
            }
            ApprovalPhase.Loading, ApprovalPhase.Sending -> Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.heightIn(max = 24.dp)); Text(stringResource(R.string.signin_sending))
            }
            ApprovalPhase.Offline -> Notice(stringResource(R.string.signin_offline), error = true)
            else -> {
                Notice(stringResource(when (phase) {
                    ApprovalPhase.Approved -> R.string.signin_approved
                    ApprovalPhase.WrongNumber -> R.string.signin_wrong_number
                    ApprovalPhase.Denied -> R.string.signin_denied
                    ApprovalPhase.AlreadyDecided -> R.string.signin_already
                    ApprovalPhase.Expired -> R.string.signin_expired
                    ApprovalPhase.Removed -> R.string.signin_removed
                    ApprovalPhase.Rejected -> R.string.signin_rejected
                    else -> R.string.signin_not_valid
                }), error = phase != ApprovalPhase.Approved)
                Button(onClick = onClose, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("signin_close")) {
                    Icon(Icons.Filled.Close, contentDescription = null); Text(stringResource(R.string.signin_close), Modifier.padding(start = 8.dp))
                }
            }
        }
    }
}

@Composable
private fun NumberButtons(choices: List<Int>, enabled: Boolean, onChoose: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        choices.forEachIndexed { i, n ->
            val cd = stringResource(R.string.signin_number_cd, n)
            Button(onClick = { onChoose(n) }, enabled = enabled,
                modifier = Modifier.weight(1f).heightIn(min = 88.dp).testTag("signin_choice_$i").semantics { contentDescription = cd }) {
                Text(n.toString(), style = MaterialTheme.typography.displaySmall)
            }
        }
    }
}

@Composable
private fun DenyButtons(enabled: Boolean, onDeny: () -> Unit, onNotMe: () -> Unit) {
    OutlinedButton(onClick = onDeny, enabled = enabled, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("signin_deny")) {
        Icon(Icons.Filled.Close, contentDescription = null); Text(stringResource(R.string.signin_deny), Modifier.padding(start = 8.dp))
    }
    OutlinedButton(onClick = onNotMe, enabled = enabled, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("signin_not_me")) {
        Icon(Icons.Filled.Warning, contentDescription = null); Text(stringResource(R.string.signin_not_me), Modifier.padding(start = 8.dp))
    }
}

@Composable
private fun Notice(text: String, error: Boolean) {
    Text(text, color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.titleMedium,
        modifier = Modifier.testTag("signin_outcome").semantics { liveRegion = LiveRegionMode.Polite })
}

// ---- settings page "Sign-in approval" ----------------------------------------------------------------------------

@HiltViewModel
class SignInSettingsViewModel @Inject constructor(private val settings: PhoneAuthSettings, private val lock: ScreenLock) : ViewModel() {
    private val _approve = MutableStateFlow(settings.approveEnabled)
    private val _fingerprint = MutableStateFlow(settings.requireFingerprint)
    private val _secure = MutableStateFlow(lock.secure())
    val approve: StateFlow<Boolean> get() = _approve
    val fingerprint: StateFlow<Boolean> get() = _fingerprint
    /** Whether the phone has a screen lock (re-read on resume: the user may have just set one). */
    val secure: StateFlow<Boolean> get() = _secure
    /**
     * Review M4 (accepted risk, Task 74b): without a screen lock anyone holding the phone can approve sign-ins and turn the fingerprint
     * requirement off. No behaviour change: only a warning row on this page.
     */
    fun noLockWarning(secure: Boolean = _secure.value): Boolean = !secure
    fun refreshLock() { _secure.value = lock.secure() }
    fun setApprove(v: Boolean) { settings.approveEnabled = v; _approve.value = settings.approveEnabled }
    fun setFingerprint(v: Boolean) { settings.requireFingerprint = v; _fingerprint.value = settings.requireFingerprint }
}

@Composable
fun SignInPage(@Suppress("UNUSED_PARAMETER") e: SettingsEnv, vm: SignInSettingsViewModel = hiltViewModel()) {
    val approve by vm.approve.collectAsStateWithLifecycle()
    val fingerprint by vm.fingerprint.collectAsStateWithLifecycle()
    val secure by vm.secure.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refreshLock() }
    val verifyOff = rememberUserVerification(stringResource(R.string.signin_prompt_off_title), stringResource(R.string.signin_prompt_off_subtitle)) { ok ->
        if (ok) vm.setFingerprint(false)
    }
    if (vm.noLockWarning(secure)) {
        Text(stringResource(R.string.signin_setting_no_lock_warning), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.testTag("signin_no_lock_warning").semantics { liveRegion = LiveRegionMode.Polite })
    }
    LabelledSwitch(stringResource(R.string.signin_setting_approve), approve, "signin_approve") { vm.setApprove(it) }
    Text(stringResource(R.string.signin_setting_approve_help), style = MaterialTheme.typography.bodySmall)
    LabelledSwitch(stringResource(R.string.signin_setting_fingerprint), fingerprint, "signin_fingerprint") { v ->
        when (FingerprintSettingPolicy.onToggle(v, secure)) {
            FingerprintSettingPolicy.Apply -> vm.setFingerprint(v)
            FingerprintSettingPolicy.VerifyFirst -> verifyOff()
        }
    }
    Text(stringResource(R.string.signin_setting_fingerprint_help), style = MaterialTheme.typography.bodySmall)
    if (!secure && fingerprint) Text(stringResource(R.string.signin_setting_no_lock), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
    Text(stringResource(R.string.signin_setting_notifications), style = MaterialTheme.typography.bodySmall)
}

// ---- main screen card: a request waiting (missed notification / notifications denied) ------------------------------

@HiltViewModel
class PendingSignInViewModel @Inject constructor(private val store: AuthRequestStore, private val sync: PendingAuthSync) : ViewModel() {
    private val _pending = MutableStateFlow<List<StoredAuth>>(emptyList())
    val pending: StateFlow<List<StoredAuth>> get() = _pending

    init { viewModelScope.launch(Dispatchers.IO) { store.changes.collect { _pending.value = runCatching { store.pending() }.getOrDefault(emptyList()) } } }

    /** App open / resume: ask the server for requests targeting this phone (best effort). */
    fun refresh() { viewModelScope.launch(Dispatchers.IO) { runCatching { sync.sync() }; _pending.value = runCatching { store.pending() }.getOrDefault(emptyList()) } }
}

@Composable
fun PendingSignInCard(vm: PendingSignInViewModel = hiltViewModel()) {
    val context = LocalContext.current
    val pending by vm.pending.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }
    val first = pending.firstOrNull() ?: return
    Card(Modifier.fillMaxWidth().testTag("main_signin_pending"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.signin_pending_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            Text(stringResource(R.string.signin_pending_body), style = MaterialTheme.typography.bodyMedium)
            Button(onClick = { context.startActivity(ApprovalActivity.intent(context, first.rid)) }, modifier = Modifier.fillMaxWidth().testTag("main_signin_review")) {
                Icon(Icons.Filled.Lock, contentDescription = null); Text(stringResource(R.string.signin_review), Modifier.padding(start = 8.dp))
            }
        }
    }
}
