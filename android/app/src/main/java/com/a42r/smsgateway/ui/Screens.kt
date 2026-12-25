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
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { hvm.refresh() }
    val pairing = state.pairing
    if (state.loading) {
        // The first open of the encrypted stores runs off the main thread; until it is done neither screen is shown.
        Row(Modifier.fillMaxSize().systemBarsPadding().padding(20.dp).testTag("loading"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            CircularProgressIndicator(Modifier.height(24.dp)); Text(stringResource(R.string.loading))
        }
        return
    }
    if (pairing != null) { GatewayShell(SettingsEnv(pairing, state, hb, vm, hvm)); return }
    Column(
        Modifier.fillMaxSize().systemBarsPadding().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineMedium)
        if (state.removedFromServer) Text(stringResource(R.string.removed_from_server), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("removed_notice"))
        PairScreen(state, vm)
        state.notice?.let { Text(it, color = MaterialTheme.colorScheme.tertiary) }
        Spacer(Modifier.height(8.dp))
        Text("v" + stringResource(R.string.version_display), style = MaterialTheme.typography.labelSmall)
    }
}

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
                    OutlinedTextField(host, { host = it.trim() }, singleLine = true, label = { Text("Server host") },
                        supportingText = { Text("Host name, e.g. sms.example.com (a pasted https:// address works too)") }, modifier = Modifier.fillMaxWidth().testTag("host"))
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

internal fun formatTime(ms: Long?): String =
    if (ms == null) "never" else java.text.DateFormat.getDateTimeInstance().format(java.util.Date(ms))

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
