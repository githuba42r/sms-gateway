package com.a42r.smsgateway.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.a42r.smsgateway.R
import com.a42r.smsgateway.sms.HistoryRequest
import kotlinx.coroutines.delay

/** Menu, Messages and history: inbound upload status, dropped/parked notices, and "Upload existing messages" with progress + Cancel. */
@Composable
fun MessagesPage(e: SettingsEnv, vm: InboundViewModel = hiltViewModel()) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh(); e.vm.refreshStatus() }
    // While a history upload runs (or messages wait), poll the small status store; nothing is pushed to the UI.
    LaunchedEffect(ui.progress != null || ui.pending > 0) { while (ui.progress != null || ui.pending > 0) { delay(2_000); vm.refresh() } }
    val now = System.currentTimeMillis()

    Text(stringResource(R.string.inbound_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
    val (line, isError) = when (val l = ui.line()) {
        InboundLine.Off -> stringResource(R.string.inbound_off) to false
        is InboundLine.AllUploaded -> (l.lastMs?.let { stringResource(R.string.inbound_all_uploaded_at, relativeText(now, it)) } ?: stringResource(R.string.inbound_all_uploaded)) to false
        is InboundLine.Waiting -> pluralStringResource(R.plurals.inbound_waiting, l.count, l.count).let { w ->
            if (l.error != null) stringResource(R.string.inbound_waiting_error, w, l.error) else w } to (l.error != null)
    }
    Text(line, color = if (isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface, modifier = Modifier.testTag("inbound_status"))
    if (!ui.receiveGranted) Text(stringResource(R.string.inbound_needs_receive), style = MaterialTheme.typography.bodySmall)
    if (ui.parkedTotal > 0) Text(pluralStringResource(R.plurals.inbound_parked, ui.parkedTotal, ui.parkedTotal), style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.tertiary, modifier = Modifier.testTag("inbound_parked"))
    if (ui.droppedUnseen > 0) Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(pluralStringResource(R.plurals.attn_inbound_dropped, ui.droppedUnseen, ui.droppedUnseen), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("inbound_dropped"))
        OutlinedButton(onClick = { vm.dismissDropped(); e.vm.refreshStatus() }, modifier = Modifier.fillMaxWidth().testTag("inbound_dropped_dismiss")) { Text(stringResource(R.string.inbound_dismiss)) }
    }
    Text(stringResource(R.string.inbound_not_default), style = MaterialTheme.typography.bodySmall)

    HorizontalDivider()
    MmsSection(vm)

    HorizontalDivider()
    Text(stringResource(R.string.history_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
    Text(stringResource(R.string.history_intro), style = MaterialTheme.typography.bodySmall)
    var days by rememberSaveable { mutableIntStateOf(HistoryRequest.DEFAULT_DAYS) }
    var refused by rememberSaveable { mutableIntStateOf(0) }
    Column(Modifier.selectableGroup()) {
        HistoryRequest.DAYS_CHOICES.forEach { d ->
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(selected = days == d, role = Role.RadioButton, onClick = { days = d }).testTag("history_days_$d"),
                verticalAlignment = Alignment.CenterVertically) {
                RadioButton(selected = days == d, onClick = null)
                Text(if (d == 0) stringResource(R.string.history_all) else pluralStringResource(R.plurals.history_days, d, d), Modifier.padding(start = 12.dp))
            }
        }
    }
    Button(onClick = { refused = if (vm.uploadExisting(days)) 0 else 1 }, enabled = ui.canStartHistory(), modifier = Modifier.fillMaxWidth().testTag("history_start")) {
        Text(stringResource(R.string.history_start))
    }
    if (!ui.readGranted) Text(stringResource(R.string.history_needs_read), style = MaterialTheme.typography.bodySmall)
    if (refused == 1) Text(stringResource(R.string.history_not_queued), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
    when (val h = ui.history()) {
        is HistoryLine.Running -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            Text(pluralStringResource(R.plurals.history_running, h.uploaded, h.uploaded), modifier = Modifier.testTag("history_status"))
            OutlinedButton(onClick = { vm.cancelHistory() }, modifier = Modifier.fillMaxWidth().testTag("history_cancel")) { Text(stringResource(R.string.cancel)) }
        }
        is HistoryLine.Finished -> Text(pluralStringResource(R.plurals.history_done, h.skipped, pluralStringResource(R.plurals.history_count, h.uploaded, h.uploaded), h.skipped, relativeText(now, h.timeMs)), modifier = Modifier.testTag("history_status"))
        is HistoryLine.Cancelled -> Text(stringResource(R.string.history_cancelled, pluralStringResource(R.plurals.history_count, h.uploaded, h.uploaded), relativeText(now, h.timeMs)), modifier = Modifier.testTag("history_status"))
        is HistoryLine.Failed -> Text(stringResource(R.string.history_failed, historyError(h.error), relativeText(now, h.timeMs)), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("history_status"))
        null -> {}
    }
    HorizontalDivider()
    Text(stringResource(R.string.inbound_privacy), style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun historyError(code: String) = when (code) {
    "no_permission" -> stringResource(R.string.history_err_permission)
    else -> code
}

/** MMS: receive follows Read SMS; sending is Beta, off by default, per phone; attachments of old messages go on Wi-Fi only by default. */
@Composable
private fun MmsSection(vm: InboundViewModel) {
    val mms by vm.mms.collectAsStateWithLifecycle()
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.mms_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
        Text(stringResource(if (mms.receiving) R.string.mms_receive_on else R.string.mms_receive_off), modifier = Modifier.testTag("mms_receive_status"))
        Text(stringResource(R.string.mms_receive_note), style = MaterialTheme.typography.bodySmall)
        LabelledSwitch(stringResource(R.string.mms_send_beta), mms.sendBeta, "mms_send_beta") { vm.setMmsSend(it) }
        Text(stringResource(R.string.mms_send_note), style = MaterialTheme.typography.bodySmall)
        if (mms.sendBeta && !mms.canSend) Text(stringResource(R.string.mms_send_needs_permission), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        LabelledSwitch(stringResource(R.string.mms_history_wifi), mms.historyWifiOnly, "mms_history_wifi") { vm.setMmsHistoryWifiOnly(it) }
        Text(stringResource(R.string.mms_limits_note), style = MaterialTheme.typography.bodySmall)
    }
}
