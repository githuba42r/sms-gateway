package com.a42r.smsgateway.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.a42r.smsgateway.R
import com.a42r.smsgateway.heartbeat.HeartbeatResult
import com.a42r.smsgateway.heartbeat.HeartbeatSettings
import com.a42r.smsgateway.heartbeat.NetworkKind

@Composable
internal fun intervalLabel(s: Int): String = when (s) {
    900 -> stringResource(R.string.interval_15m)
    1_800 -> stringResource(R.string.interval_30m)
    3_600 -> stringResource(R.string.interval_1h)
    10_800 -> stringResource(R.string.interval_3h)
    21_600 -> stringResource(R.string.interval_6h)
    86_400 -> stringResource(R.string.interval_24h)
    else -> pluralStringResource(R.plurals.interval_other, s / 60, s / 60)
}

@Composable
internal fun networkLabel(n: NetworkKind): String = stringResource(when (n) {
    NetworkKind.Wifi -> R.string.network_wifi
    NetworkKind.Cellular -> R.string.network_cellular
    NetworkKind.Ethernet -> R.string.network_ethernet
    NetworkKind.None -> R.string.network_none
})

@Composable
internal fun networkLabel(wire: String): String = networkLabel(NetworkKind.values().firstOrNull { it.wire == wire } ?: NetworkKind.None)

@Composable
internal fun resultText(r: HeartbeatResult): String = when (r.kind) {
    HeartbeatResult.Kind.Ok -> stringResource(R.string.hb_ok)
    HeartbeatResult.Kind.Unauthorized -> stringResource(R.string.hb_unauthorized)
    HeartbeatResult.Kind.RateLimited -> stringResource(R.string.hb_rate_limited)
    HeartbeatResult.Kind.Rejected -> stringResource(R.string.hb_rejected, r.http ?: 0)
    HeartbeatResult.Kind.ServerError -> stringResource(R.string.hb_server_error, r.http ?: 0)
    HeartbeatResult.Kind.Network -> stringResource(R.string.hb_network)
}

/** The Paired screen's local battery/network line (charging is shown here only, never sent). */
@Composable
fun LocalStatusRows(ui: HeartbeatUi) {
    val b = ui.local.battery
    Column {
        Text(stringResource(R.string.local_battery), style = MaterialTheme.typography.labelMedium)
        Text(when {
            b == null -> stringResource(R.string.local_battery_unknown)
            ui.local.charging == true -> stringResource(R.string.local_battery_charging, b)
            else -> stringResource(R.string.local_battery_value, b)
        })
    }
    Column {
        Text(stringResource(R.string.local_network), style = MaterialTheme.typography.labelMedium)
        Text(networkLabel(ui.local.network))
    }
}

@Composable
fun HeartbeatSettingsBody(ui: HeartbeatUi, onInterval: (Int) -> Unit, onSendNow: () -> Unit) {
    var requested by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        LocalStatusRows(ui)
        Text(stringResource(R.string.settings_intro), style = MaterialTheme.typography.bodySmall)

        Text(stringResource(R.string.settings_interval_title), style = MaterialTheme.typography.titleMedium)
        Column(Modifier.selectableGroup()) {
            (HeartbeatSettings.PRESETS_S + listOfNotNull(ui.intervalS.takeIf { it !in HeartbeatSettings.PRESETS_S })).forEach { s ->
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(selected = ui.intervalS == s, role = Role.RadioButton, onClick = { onInterval(s) }).testTag("interval_$s"),
                    verticalAlignment = Alignment.CenterVertically,
                ) { RadioButton(selected = ui.intervalS == s, onClick = null); Text(intervalLabel(s), Modifier.padding(start = 12.dp)) }
            }
        }

        Button(onClick = { requested = true; onSendNow() }, modifier = Modifier.fillMaxWidth().testTag("send_heartbeat_now")) {
            Icon(Icons.Filled.Refresh, contentDescription = null); Text(stringResource(R.string.send_heartbeat_now), Modifier.padding(start = 8.dp))
        }
        if (requested) Text(stringResource(R.string.send_heartbeat_queued), style = MaterialTheme.typography.bodySmall)

        Column {
            Text(stringResource(R.string.settings_last_heartbeat), style = MaterialTheme.typography.labelMedium)
            Text(ui.last?.let { stringResource(R.string.settings_last_line, formatWhen(it.timeMs), resultText(it)) } ?: stringResource(R.string.settings_last_never),
                color = if (ui.last != null && ui.last.kind != HeartbeatResult.Kind.Ok) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                modifier = Modifier.testTag("last_heartbeat"))
        }
        ui.sent?.let { s ->
            Text(stringResource(R.string.settings_sent_title), style = MaterialTheme.typography.labelMedium)
            Text(stringResource(R.string.settings_sent_battery, s.battery?.let { stringResource(R.string.local_battery_value, it) } ?: stringResource(R.string.local_battery_unknown)))
            Text(stringResource(R.string.settings_sent_network, networkLabel(s.network)))
        }

    }
}

/** "Contacts: synced 1,234 · 2 h ago" / "Not allowed" / "Off: permission not granted", and the Sync contacts now button. */
@Composable
fun ContactsSyncSection(ui: HeartbeatUi, onSyncNow: () -> Boolean) {
    var answer by remember { mutableStateOf<Boolean?>(null) }
    val now = System.currentTimeMillis()
    val n = java.text.NumberFormat.getIntegerInstance()
    val (line, isError) = when (val s = ui.contacts) {
        ContactsStatus.Off -> stringResource(R.string.contacts_off) to false
        ContactsStatus.NotAllowed -> stringResource(R.string.contacts_not_allowed) to false
        ContactsStatus.Waiting -> stringResource(R.string.contacts_waiting) to false
        is ContactsStatus.Synced -> stringResource(R.string.contacts_synced, n.format(s.count), relativeText(now, s.timeMs)) +
            (if (s.truncated) " " + stringResource(R.string.contacts_truncated, n.format(20_000)) else "") to false
        is ContactsStatus.Failed -> stringResource(R.string.contacts_failed, s.error, relativeText(now, s.timeMs)) to true
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.contacts_title), style = MaterialTheme.typography.titleMedium)
        Text(line, color = if (isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface, modifier = Modifier.testTag("contacts_status"))
        val (editLine, editError) = when (val e = ui.contactEdits) {
            ContactEditsStatus.Off -> stringResource(R.string.contacts_edits_off) to false
            ContactEditsStatus.NeedsRead -> stringResource(R.string.contacts_edits_needs_read) to false
            ContactEditsStatus.Waiting -> stringResource(R.string.contacts_edits_waiting) to false
            is ContactEditsStatus.Applied -> stringResource(R.string.contacts_edits_applied, n.format(e.total), relativeText(now, e.timeMs)) to false
            is ContactEditsStatus.Failed -> stringResource(R.string.contacts_edits_failed, e.error, relativeText(now, e.timeMs)) to true
        }
        Text(editLine, color = if (editError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface, modifier = Modifier.testTag("contact_edits_status"))
        Button(onClick = { answer = onSyncNow() }, enabled = ui.contactsGranted, modifier = Modifier.fillMaxWidth().testTag("sync_contacts_now")) {
            Icon(Icons.Filled.Person, contentDescription = null); Text(stringResource(R.string.contacts_sync_now), Modifier.padding(start = 8.dp))
        }
        if (!ui.contactsGranted) Text(stringResource(R.string.contacts_needs_permission), style = MaterialTheme.typography.bodySmall)
        if (answer == true) Text(stringResource(R.string.contacts_queued), style = MaterialTheme.typography.bodySmall)
        Text(stringResource(R.string.contacts_privacy), style = MaterialTheme.typography.bodySmall)
    }
}

/** SIMs as last reported to the server (labels and last four digits only) and where to choose the default. */
@Composable
fun ReportedSims(ui: HeartbeatUi) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(stringResource(R.string.settings_sims_title), style = MaterialTheme.typography.titleMedium)
        val sims = ui.sent?.sims.orEmpty()
        if (sims.isEmpty()) Text(stringResource(R.string.settings_sims_none), style = MaterialTheme.typography.bodySmall)
        sims.forEach {
            Text(when {
                it.last4.isEmpty() -> stringResource(R.string.settings_sim_row_no_number, it.label?.takeIf { l -> l.isNotBlank() } ?: stringResource(R.string.sim_fallback, it.subscriptionId))
                it.label.isNullOrBlank() -> stringResource(R.string.settings_sim_row_unnamed, it.subscriptionId, it.last4)
                else -> stringResource(R.string.settings_sim_row, it.label, it.last4)
            })
        }
        Text(stringResource(R.string.settings_sim_default_note), style = MaterialTheme.typography.bodySmall)
    }
}

internal fun formatWhen(ms: Long): String = java.text.DateFormat.getDateTimeInstance().format(java.util.Date(ms))
