package com.a42r.smsgateway.ui

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.a42r.smsgateway.R
import com.a42r.smsgateway.ui.ChecklistRow.Id
import com.a42r.smsgateway.ui.ChecklistRow.State

private val PHONE_PERMISSIONS = arrayOf(Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_PHONE_NUMBERS)

private fun granted(c: Context, p: String) = ContextCompat.checkSelfPermission(c, p) == PackageManager.PERMISSION_GRANTED

internal fun openAppInfoSettings(c: Context) {
    c.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).setData(Uri.fromParts("package", c.packageName, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

/** Live status of every setup step with one action each (Task 17 added Receive SMS and the optional Read existing messages). */
@Composable
fun OnboardingScreen(hvm: HeartbeatViewModel) {
    val context = LocalContext.current
    val activity = context as? Activity
    val ui by hvm.ui.collectAsStateWithLifecycle()
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { hvm.refresh(); tick++ }

    fun snapshot(name: String, perms: Array<String>): PermissionSnapshot = PermissionSnapshot(
        granted = perms.all { granted(context, it) }, asked = hvm.permissionAsked(name),
        canAskAgain = activity?.let { a -> perms.any { ActivityCompat.shouldShowRequestPermissionRationale(a, it) } } ?: false,
    )
    val recomposeOnAnswer = tick      // read so a permission answer or a resume re-evaluates every row
    val inputs = ChecklistInputs(
        sdk = Build.VERSION.SDK_INT,
        sendSms = snapshot("sms", arrayOf(Manifest.permission.SEND_SMS)),
        phone = snapshot("phone", PHONE_PERMISSIONS),
        notifications = if (Build.VERSION.SDK_INT >= 33) snapshot("notifications", arrayOf(Manifest.permission.POST_NOTIFICATIONS))
            else PermissionSnapshot(true, false, false),
        batteryUnrestricted = ui.batteryUnrestricted,
        contacts = snapshot("contacts", arrayOf(Manifest.permission.READ_CONTACTS)),
        writeContacts = snapshot("write_contacts", arrayOf(Manifest.permission.WRITE_CONTACTS)),
        receiveSms = snapshot("receive_sms", arrayOf(Manifest.permission.RECEIVE_SMS)),
        readSms = snapshot("read_sms", arrayOf(Manifest.permission.READ_SMS)),
        receiveMms = snapshot("receive_mms", arrayOf(Manifest.permission.RECEIVE_MMS)),
    )
    val checklist = Checklist.build(inputs)

    val smsLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("sms"); tick++ }
    val phoneLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { hvm.markPermissionAsked("phone"); tick++ }
    // The answer starts (granted) or leaves off (denied) contacts sync through HeartbeatViewModel.refresh -> reconcilePermission.
    val contactsLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("contacts"); hvm.refresh(); tick++ }
    val writeContactsLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("write_contacts"); hvm.refresh(); tick++ }
    val receiveLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("receive_sms"); tick++ }
    val readSmsLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("read_sms"); tick++ }
    val receiveMmsLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("receive_mms"); tick++ }
    val notifLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hvm.markPermissionAsked("notifications"); tick++ }

    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(
            stringResource(if (checklist.allSet) R.string.setup_all_set else R.string.setup_todo),
            color = if (checklist.allSet) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.tertiary,
            style = MaterialTheme.typography.titleMedium, modifier = Modifier.testTag("setup_summary"),
        )
        checklist.rows.forEach { row ->
            when (row.id) {
                Id.SendSms -> StepRow(row, R.string.step_sms_title, R.string.step_sms_why, "setup_sms", R.string.step_sms_action,
                    { smsLauncher.launch(Manifest.permission.SEND_SMS) }, { openAppInfoSettings(context) })
                Id.ReceiveSms -> StepRow(row, R.string.step_receive_title, R.string.step_receive_why, "setup_receive_sms", R.string.step_receive_action,
                    { receiveLauncher.launch(Manifest.permission.RECEIVE_SMS) }, { openAppInfoSettings(context) })
                Id.ReadSms -> StepRow(row, R.string.step_readsms_title, R.string.step_readsms_why, "setup_read_sms", R.string.step_readsms_action,
                    { readSmsLauncher.launch(Manifest.permission.READ_SMS) }, { openAppInfoSettings(context) })
                Id.ReceiveMms -> StepRow(row, R.string.step_mms_title, R.string.step_mms_why, "setup_receive_mms", R.string.step_mms_action,
                    { receiveMmsLauncher.launch(Manifest.permission.RECEIVE_MMS) }, { openAppInfoSettings(context) })
                Id.PhoneInfo -> StepRow(row, R.string.step_phone_title, R.string.step_phone_why, "setup_phone", R.string.step_phone_action,
                    { phoneLauncher.launch(PHONE_PERMISSIONS) }, { openAppInfoSettings(context) })
                Id.Notifications -> StepRow(row, R.string.step_notif_title, R.string.step_notif_why, "setup_notifications", R.string.step_notif_action,
                    { if (Build.VERSION.SDK_INT >= 33) notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS) }, { openAppInfoSettings(context) })
                Id.Battery -> StepRow(row, R.string.step_battery_title, if (row.state == State.Ok) R.string.step_battery_ok else R.string.step_battery_why,
                    "setup_battery", R.string.step_battery_action, { openAppInfoSettings(context) }, { openAppInfoSettings(context) }) {
                    if (row.state != State.Ok) OutlinedButton(onClick = { openBatteryList(context) }, modifier = Modifier.fillMaxWidth().testTag("setup_battery_list")) { Text(stringResource(R.string.step_battery_list_action)) }
                }
                Id.Contacts -> StepRow(row, R.string.step_contacts_title, R.string.step_contacts_why, "setup_contacts", R.string.step_contacts_action,
                    { contactsLauncher.launch(Manifest.permission.READ_CONTACTS) }, { openAppInfoSettings(context) })
                Id.WriteContacts -> StepRow(row, R.string.step_write_contacts_title, R.string.step_write_contacts_why, "setup_write_contacts", R.string.step_write_contacts_action,
                    { writeContactsLauncher.launch(Manifest.permission.WRITE_CONTACTS) }, { openAppInfoSettings(context) })
                Id.RestrictedSettings -> Column(Modifier.testTag("setup_restricted"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(stringResource(R.string.step_restricted_title), style = MaterialTheme.typography.titleMedium,
                        color = if (checklist.highlightRestricted) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                    Text(stringResource(R.string.step_restricted_body), style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(onClick = { openAppInfoSettings(context) }, modifier = Modifier.fillMaxWidth().testTag("setup_restricted_app_info")) { Text(stringResource(R.string.step_open_app_info)) }
                }
                else -> {}
            }
        }
    }
}

private fun openBatteryList(c: Context) {
    // The settings LIST only; the one-tap REQUEST_IGNORE_BATTERY_OPTIMIZATIONS prompt is policy-restricted and is not used.
    try { c.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    catch (e: Exception) { openAppInfoSettings(c) }
}

@Composable
private fun StepRow(
    row: ChecklistRow, title: Int, why: Int, tag: String, actionLabel: Int, onAction: () -> Unit, onAppInfo: () -> Unit,
    extra: @Composable () -> Unit = {},
) {
    val optional = row.id in Checklist.OPTIONAL
    val contactsDenied = optional && (row.state == State.PermanentlyDenied || row.state == State.NotAllowed)
    val status = stringResource(when {
        contactsDenied -> R.string.status_not_allowed
        else -> when (row.state) {
        State.Ok -> R.string.status_done
        State.Optional -> R.string.status_optional
        State.NotAllowed -> R.string.status_not_allowed
        State.NeedsAction -> R.string.status_needed
        State.PermanentlyDenied -> R.string.status_blocked
        State.NotApplicable -> R.string.status_na
        State.Guidance -> R.string.status_info
        } })
    val mark = when (row.state) { State.Ok, State.NotApplicable -> "✓ "; else -> "• " }       // text + symbol, never colour alone
    Column(Modifier.testTag(tag).semantics(mergeDescendants = true) { stateDescription = status }, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(mark + stringResource(title), style = MaterialTheme.typography.titleMedium)
        Text(status, style = MaterialTheme.typography.labelMedium,
            color = if (row.state == State.Ok || row.state == State.NotApplicable) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.tertiary)
        if (row.state != State.NotApplicable) Text(stringResource(why), style = MaterialTheme.typography.bodySmall)
        when (row.state) {
            State.Optional, State.NotAllowed -> OutlinedButton(onClick = onAction, modifier = Modifier.fillMaxWidth().testTag("${tag}_action")) { Text(stringResource(actionLabel)) }
            State.NeedsAction -> if (row.id != Id.Battery) OutlinedButton(onClick = onAction, modifier = Modifier.fillMaxWidth().testTag("${tag}_action")) { Text(stringResource(actionLabel)) }
                else OutlinedButton(onClick = onAppInfo, modifier = Modifier.fillMaxWidth().testTag("${tag}_action")) { Text(stringResource(actionLabel)) }
            State.PermanentlyDenied -> {
                Text(stringResource(when (row.id) { Id.Contacts -> R.string.step_contacts_denied_hint; Id.ReadSms -> R.string.step_readsms_denied_hint; Id.WriteContacts -> R.string.step_write_contacts_denied_hint; Id.ReceiveMms -> R.string.step_mms_denied_hint; else -> R.string.step_denied_hint }),
                    style = MaterialTheme.typography.bodySmall)
                OutlinedButton(onClick = onAppInfo, modifier = Modifier.fillMaxWidth().testTag("${tag}_app_info")) { Text(stringResource(R.string.step_open_app_info)) }
            }
            else -> {}
        }
        extra()
    }
}
