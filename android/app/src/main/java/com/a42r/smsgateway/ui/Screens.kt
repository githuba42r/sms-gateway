package com.a42r.smsgateway.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.selection.toggleable
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.foundation.layout.systemBarsPadding
import com.a42r.smsgateway.R
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.sms.SendLimiter
import com.google.android.gms.common.GoogleApiAvailability
import com.google.android.gms.common.ConnectionResult
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning

private val PHONE_PERMS = arrayOf(Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_PHONE_NUMBERS)

@Composable
fun GatewayApp(vm: PairViewModel, hvm: HeartbeatViewModel = androidx.hilt.navigation.compose.hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val hb by hvm.ui.collectAsStateWithLifecycle()
    var screen by rememberSaveable { mutableStateOf(Screen.Home) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { hvm.refresh() }
    // After a pairing the setup checklist opens by itself, once.
    LaunchedEffect(state.pairing != null) { if (state.pairing != null && hvm.consumeAutoSetup()) screen = Screen.Setup }
    if (state.pairing == null) screen = Screen.Home
    androidx.activity.compose.BackHandler(enabled = screen != Screen.Home) { screen = Screen.Home }
    Column(
        Modifier.fillMaxSize().systemBarsPadding().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineMedium)
        val pairing = state.pairing
        when {
            pairing == null -> PairScreen(state, vm)
            screen == Screen.Setup -> OnboardingScreen(hvm) { screen = Screen.Home }
            screen == Screen.Settings -> SettingsScreen(hb, pairing.serverUrl, hvm::setInterval, hvm::sendNow) { screen = Screen.Home }
            else -> PairedScreen(pairing, state, vm) {
                LocalStatusRows(hb)
                OutlinedButton(onClick = { screen = Screen.Setup }, modifier = Modifier.fillMaxWidth().testTag("open_setup")) { Text(stringResource(R.string.open_setup)) }
                OutlinedButton(onClick = { screen = Screen.Settings }, modifier = Modifier.fillMaxWidth().testTag("open_settings")) { Text(stringResource(R.string.open_settings)) }
            }
        }
        state.notice?.let { Text(it, color = MaterialTheme.colorScheme.tertiary) }
        Spacer(Modifier.height(8.dp))
        Text("v" + stringResource(R.string.version_display), style = MaterialTheme.typography.labelSmall)
    }
}

private enum class Screen { Home, Setup, Settings }

@Composable
fun PairScreen(state: UiState, vm: PairViewModel) {
    val context = LocalContext.current
    var manual by remember { mutableStateOf(false) }
    var rationale by remember { mutableStateOf(false) }
    var afterPermissions by remember { mutableStateOf<(() -> Unit)?>(null) }

    val permLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
        if (!res.values.all { it }) vm.noticeNoSimPermission()
        afterPermissions?.invoke(); afterPermissions = null
    }
    /** Ask for phone permissions (with a rationale) once, then run [action] whatever the answer. */
    fun withPhonePermissions(action: () -> Unit) {
        val have = PHONE_PERMS.all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
        if (have) action() else { afterPermissions = action; rationale = true }
    }

    state.pairingResetMs?.let {
        Text("This phone's pairing was reset on ${formatTime(it)}: its encrypted storage could not be read any more (for example after the " +
            "phone's encryption keys were lost). Nothing on the server was changed. Remove the old device in the web UI (Devices) and pair again.",
            color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("pairing_reset"))
    }
    if (state.storageUnavailable) {
        Text("Secure storage on this phone cannot be opened right now (the phone may still be starting up). Nothing was deleted. " +
            "Wait a minute and reopen the app before pairing.", color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("storage_unavailable"))
    }
    Text("Pair this phone with your SMS Gateway server. In the web UI choose Devices, then Pair, and scan the QR code shown there.")
    Button(
        enabled = !state.busy, modifier = Modifier.fillMaxWidth().testTag("scan"),
        onClick = { withPhonePermissions { scan(context, vm) } },
    ) { Text("Scan QR code") }
    OutlinedButton(
        enabled = !state.busy, modifier = Modifier.fillMaxWidth().testTag("manual"),
        onClick = { manual = true },
    ) { Text("Pair with host and code") }
    if (state.busy) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { CircularProgressIndicator(Modifier.height(24.dp)); Text("Pairing…") }
    state.error?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("error")) }

    if (rationale) AlertDialog(
        onDismissRequest = { rationale = false },
        title = { Text("Phone access") },
        text = { Text("SMS Gateway reads which SIM cards and phone numbers this phone has so the server can offer them as sending lines. If you decline, the phone registers with no SIM numbers.") },
        confirmButton = { TextButton(onClick = { rationale = false; permLauncher.launch(PHONE_PERMS) }) { Text("Continue") } },
        dismissButton = { TextButton(onClick = { rationale = false; vm.noticeNoSimPermission(); afterPermissions?.invoke(); afterPermissions = null }) { Text("Not now") } },
    )
    if (manual) {
        var host by remember { mutableStateOf("") }
        var code by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { manual = false },
            title = { Text("Pair with host and code") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Enter your server's host name (for example sms.example.com) and the 8-character code from the web UI (Devices, Pair). The phone connects to the host over HTTPS and asks you to confirm it before pairing.")
                    OutlinedTextField(host, { host = it.trim() }, singleLine = true, label = { Text("Server host") }, modifier = Modifier.fillMaxWidth().testTag("host"))
                    OutlinedTextField(code, { code = it.uppercase().take(8) }, singleLine = true, label = { Text("8-character code") }, modifier = Modifier.fillMaxWidth().testTag("code"))
                }
            },
            confirmButton = { TextButton(onClick = { manual = false; withPhonePermissions { vm.manual(host, code) } }) { Text("Continue") } },
            dismissButton = { TextButton(onClick = { manual = false }) { Text("Cancel") } },
        )
    }
    state.pending?.let { p ->
        AlertDialog(
            onDismissRequest = { vm.cancelPending() },
            title = { Text("Pair with this server?") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row1("Server", p.host)
                    Row1("Firebase project", p.projectId)
                    Text("This server will be able to send SMS from this phone. Only continue if you recognise this server.", color = MaterialTheme.colorScheme.error)
                }
            },
            confirmButton = { TextButton(onClick = { vm.confirmPending() }, enabled = !state.busy, modifier = Modifier.testTag("confirm_pair")) { Text("Pair") } },
            dismissButton = { TextButton(onClick = { vm.cancelPending() }, modifier = Modifier.testTag("cancel_pair")) { Text("Cancel") } },
        )
    }
}

private fun scan(context: android.content.Context, vm: PairViewModel) {
    if (GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(context) != ConnectionResult.SUCCESS) {
        vm.reportError("Google Play services is missing or out of date, so the QR scanner and push notifications cannot work on this phone."); return
    }
    val options = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).enableAutoZoom().build()
    GmsBarcodeScanning.getClient(context, options).startScan()
        .addOnSuccessListener { b -> b.rawValue?.let { vm.scanned(it) } ?: vm.reportError("The QR code was empty.") }
        .addOnFailureListener { e -> vm.reportError("Scanner unavailable (${e.message}). Use Pair with host and code.") }
}

@Composable
fun PairedScreen(p: Pairing, state: UiState, vm: PairViewModel, extras: @Composable () -> Unit = {}) {
    var confirm by remember { mutableStateOf(false) }
    Text("Paired", style = MaterialTheme.typography.titleLarge)
    Row1("Server", p.serverUrl)
    Row1("Device id", p.deviceId)
    Row1("FCM project", p.fcm?.projectId ?: "(none)")
    Row1("FCM token", when (state.tokenPresent) { true -> "present"; false -> "missing"; null -> "checking…" })
    Row1("Last error", state.error ?: "none")
    if (state.pairingInvalid) Text("The server rejected this phone (401). First check the phone's date and time are set automatically (a clock more than 5 minutes off is rejected). If the clock is right, the device was removed or blocked on the server: unpair and pair again.", color = MaterialTheme.colorScheme.error)
    Row1("Last doorbell", formatTime(state.lastDoorbellMs))
    Row1("Last job", (state.lastJobState ?: "none") + (state.lastJobMs?.let { " at " + formatTime(it) } ?: ""))
    extras()
    SmsPermissionRow(state, vm)
    LimitsSection(state, vm)
    OutlinedButton(onClick = { confirm = true }, modifier = Modifier.fillMaxWidth().testTag("unpair")) { Text("Unpair") }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false },
        title = { Text("Unpair this phone?") },
        text = { Text("Removes the pairing, device key and push token from this phone. Also remove the device in the web UI.") },
        confirmButton = { TextButton(onClick = { confirm = false; vm.unpair() }) { Text("Unpair") } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
    )
}

private fun formatTime(ms: Long?): String =
    if (ms == null) "never" else java.text.DateFormat.getDateTimeInstance().format(java.util.Date(ms))

@Composable
private fun SmsPermissionRow(state: UiState, vm: PairViewModel) {
    val context = LocalContext.current
    val activity = context as? android.app.Activity
    var rationale by remember { mutableStateOf(false) }
    var tick by remember { mutableStateOf(0) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { vm.markSmsPermissionAsked(); tick++; vm.refreshStatus() }
    val advice = PermissionAdvice.of(
        granted = state.smsPermission, askedBefore = vm.smsPermissionAsked() || tick > 0,
        canAskAgain = activity?.let { androidx.core.app.ActivityCompat.shouldShowRequestPermissionRationale(it, Manifest.permission.SEND_SMS) } ?: false,
        sdk = android.os.Build.VERSION.SDK_INT,
    )
    Row1("Sending SMS", if (state.smsPermission) "allowed" else "not allowed (jobs will fail with permission_denied)")
    if (!state.smsPermission) {
        if (advice.state == PermissionAdvice.State.PermanentlyDenied) {
            Text("Android will not show the permission dialog again. Open App info, Permissions, SMS, and allow it there.")
            OutlinedButton(onClick = { openAppInfo(context) }, modifier = Modifier.fillMaxWidth().testTag("app_info")) { Text("Open App info") }
        } else {
            OutlinedButton(onClick = { rationale = true }, modifier = Modifier.fillMaxWidth().testTag("allow_sms")) { Text("Allow sending SMS") }
        }
        if (advice.restrictedSettingsHint) Text(PermissionAdvice.RESTRICTED_SETTINGS_TEXT, style = MaterialTheme.typography.bodySmall)
    }
    if (rationale) AlertDialog(
        onDismissRequest = { rationale = false },
        title = { Text("Allow sending SMS") },
        text = { Text("When your server asks, this phone sends the text message you (or your API token) queued, from this phone's SIM. Without this permission every send job is reported back as failed. Nothing is sent from this screen.") },
        confirmButton = { TextButton(onClick = { rationale = false; launcher.launch(Manifest.permission.SEND_SMS) }) { Text("Continue") } },
        dismissButton = { TextButton(onClick = { rationale = false }) { Text("Not now") } },
    )
}

private fun openAppInfo(context: android.content.Context) {
    context.startActivity(android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
        .setData(android.net.Uri.fromParts("package", context.packageName, null)).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
}

/** Settings: the phone-local blast limits. The server cannot change them. */
@Composable
private fun LimitsSection(state: UiState, vm: PairViewModel) {
    var hour by remember(state.limits) { mutableStateOf(state.limits.perHour.toString()) }
    var day by remember(state.limits) { mutableStateOf(state.limits.perDay.toString()) }
    var premium by remember(state.limits) { mutableStateOf(state.limits.premiumDeny) }
    var country by remember(state.limits) { mutableStateOf(state.limits.simCountryOnly) }
    Text("Settings: sending limits", style = MaterialTheme.typography.titleMedium)
    state.limitsResetMs?.let {
        Text("Your sending limits were reset to the defaults on ${formatTime(it)} because their encrypted storage could not be read. Check them and save again.",
            color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("limits_reset"))
    }
    if (state.limitsUnavailable) Text("The limits storage cannot be opened right now, so every send is refused until it can. Nothing was deleted.",
        color = MaterialTheme.colorScheme.error)
    Text("These limits protect you if the server is ever compromised. Only this phone can change them. Messages over a limit are not sent and are reported as failed (limit_exceeded). Max ${SendLimiter.MAX_PARTS} SMS parts per message (fixed).", style = MaterialTheme.typography.bodySmall)
    Row1("Used", "${state.usage.hour} in the last hour, ${state.usage.day} in the last 24 hours")
    OutlinedTextField(hour, { hour = it.filter(Char::isDigit).take(4) }, singleLine = true, label = { Text("Max sends per hour") }, modifier = Modifier.fillMaxWidth().testTag("limit_hour"))
    OutlinedTextField(day, { day = it.filter(Char::isDigit).take(4) }, singleLine = true, label = { Text("Max sends per day") }, modifier = Modifier.fillMaxWidth().testTag("limit_day"))
    LabelledSwitch("Block premium-rate and shared-cost numbers", premium, "limit_premium") { premium = it }
    LabelledSwitch("Only numbers in my SIM's country", country, "limit_country") { country = it }
    Button(onClick = { vm.saveLimits(hour.toIntOrNull(), day.toIntOrNull(), premium, country) }, modifier = Modifier.fillMaxWidth().testTag("limit_save")) { Text("Save limits") }
    state.lastLimit?.let { Text("Last job refused by a limit: ${limitText(it)}${state.lastLimitMs?.let { t -> " at " + formatTime(t) } ?: ""}", color = MaterialTheme.colorScheme.tertiary) }
}

private fun limitText(detail: String) = when (detail) {
    "hour" -> "hourly limit reached"
    "day" -> "daily limit reached"
    "parts" -> "message needs more than ${SendLimiter.MAX_PARTS} SMS parts"
    "premium" -> "premium-rate or shared-cost number"
    "country" -> "number is outside your SIM's country"
    "country_unknown" -> "SIM country unknown (the country limit is on)"
    else -> detail
}

/** The whole row (switch + text) is one toggleable element, so TalkBack reads the label with the state and the row is the touch target. */
@Composable
private fun LabelledSwitch(label: String, checked: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag(tag)
            .toggleable(value = checked, role = Role.Switch, onValueChange = onChange),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        androidx.compose.material3.Switch(checked = checked, onCheckedChange = null)
        Text(label)
    }
}

@Composable
private fun Row1(label: String, value: String) {
    Column { Text(label, style = MaterialTheme.typography.labelMedium); Text(value, style = MaterialTheme.typography.bodyLarge) }
}

@Composable
fun TextEntryDialog(title: String, message: String, label: String, onDismiss: () -> Unit, onOk: (String) -> Unit) {
    var text by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss, title = { Text(title) },
        text = { Column { Text(message); OutlinedTextField(text, { text = it }, label = { Text(label) }, modifier = Modifier.fillMaxWidth()) } },
        confirmButton = { TextButton(onClick = { onOk(text) }) { Text("OK") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
