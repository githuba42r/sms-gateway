package com.a42r.smsgateway.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.a42r.smsgateway.BuildConfig
import com.a42r.smsgateway.R
import com.a42r.smsgateway.sms.SendLimiter
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** The paired app: a calm main screen, a hamburger drawer, and one full screen per settings page. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GatewayShell(env: SettingsEnv) {
    var savedId by rememberSaveable { mutableStateOf<String?>(null) }
    val nav = SettingsNav.restore(savedId)
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    // After a pairing the setup checklist opens by itself, once.
    LaunchedEffect(Unit) { if (env.hvm.consumeAutoSetup()) savedId = nav.open("setup").savedId }
    BackHandler(enabled = drawer.isOpen) { scope.launch { drawer.close() } }
    BackHandler(enabled = !nav.onMain && !drawer.isOpen) { savedId = nav.back().savedId }

    ModalNavigationDrawer(
        drawerState = drawer, gesturesEnabled = nav.onMain,
        drawerContent = {
            ModalDrawerSheet {
                Text(stringResource(R.string.menu_drawer_title), style = MaterialTheme.typography.titleLarge,
                    modifier = Modifier.padding(horizontal = 28.dp, vertical = 16.dp).semantics { heading() })
                Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 12.dp)) {
                    nav.drawerEntries.forEach { page ->
                        NavigationDrawerItem(
                            label = { Text(stringResource(page.titleRes)) }, selected = false, modifier = Modifier.testTag("drawer_${page.id}"),
                            onClick = { savedId = nav.open(page.id).savedId; scope.launch { drawer.close() } },
                        )
                    }
                }
            }
        },
    ) {
        val page = nav.current
        Scaffold(
            topBar = {
                TopAppBar(
                    title = {
                        // Changing the title (a polite live region) makes TalkBack announce the page that opened.
                        Text(stringResource(page?.titleRes ?: R.string.app_name),
                            modifier = Modifier.semantics { heading(); liveRegion = LiveRegionMode.Polite }.testTag("page_title"))
                    },
                    navigationIcon = {
                        if (page == null) IconButton(onClick = { scope.launch { drawer.open() } }, modifier = Modifier.testTag("menu")) {
                            Icon(Icons.Filled.Menu, contentDescription = stringResource(R.string.menu))
                        } else IconButton(onClick = { savedId = nav.back().savedId }, modifier = Modifier.testTag("page_back")) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.back))
                        }
                    },
                )
            },
        ) { pad ->
            Column(Modifier.fillMaxSize().padding(pad).verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                if (page == null) MainScreen(env) else {
                    env.state.notice?.let { Text(it, color = MaterialTheme.colorScheme.tertiary) }
                    page.content(env)
                }
            }
        }
    }
}

// ---- main screen: connection, last message, last ping, and nothing else --------------------------------------------

@Composable
fun MainScreen(env: SettingsEnv) {
    val st = env.state
    val now by produceState(System.currentTimeMillis()) { while (true) { delay(30_000); value = System.currentTimeMillis() } }
    val s = MainStatus.of(MainInputs(now, env.hb.intervalS, env.hb.last, env.hb.lastOkMs, st.pairingInvalid, st.storageUnavailable, st.pairingResetMs,
        st.limitsResetMs, st.limitsUnavailable, st.lastJobState, st.lastJobMs, st.lastInbound, st.inboundDroppedUnseen))
    st.notice?.let { Text(it, color = MaterialTheme.colorScheme.tertiary, modifier = Modifier.testTag("main_notice")) }
    s.attention?.let { AttentionBanner(it, st) }
    PendingSignInCard()
    NumberConflictBanner()
    val connText = stringResource(when (s.connection) {
        Connection.Connected -> R.string.conn_connected
        Connection.NotConnected -> R.string.conn_not_connected
        Connection.NeedsAttention -> R.string.conn_attention
    })
    StatusCard(stringResource(R.string.conn_label), connText, null, "main_connection",
        valueColor = when (s.connection) { Connection.Connected -> MaterialTheme.colorScheme.primary; Connection.NotConnected -> MaterialTheme.colorScheme.onSurface; else -> MaterialTheme.colorScheme.error },
        mark = when (s.connection) { Connection.Connected -> "✓ "; Connection.NotConnected -> "• "; else -> "! " })
    val m = s.lastMessage
    StatusCard(stringResource(R.string.main_last_message),
        m?.let { stringResource(R.string.msg_line, stringResource(if (it.direction == Direction.Sent) R.string.dir_sent else R.string.dir_received), stringResource(messageStatusRes(it.status))) }
            ?: stringResource(R.string.main_no_messages),
        m?.let { whenText(now, it.timeMs) }, "main_last_message")
    StatusCard(stringResource(R.string.main_last_ping), s.lastPingMs?.let { relativeText(now, it) } ?: stringResource(R.string.main_never),
        s.lastPingMs?.let { formatWhen(it) }, "main_last_ping")
}

private fun messageStatusRes(s: MessageStatus) = when (s) {
    MessageStatus.Sending -> R.string.msg_sending; MessageStatus.Sent -> R.string.msg_sent; MessageStatus.Delivered -> R.string.msg_delivered
    MessageStatus.Failed -> R.string.msg_failed; MessageStatus.Unknown -> R.string.msg_unknown
    MessageStatus.Uploading -> R.string.msg_uploading; MessageStatus.Uploaded -> R.string.msg_uploaded; MessageStatus.NotUploaded -> R.string.msg_not_uploaded
}

@Composable
internal fun relativeText(now: Long, then: Long): String = when (val r = relativeTime(now, then)) {
    RelativeTime.JustNow -> stringResource(R.string.time_just_now)
    is RelativeTime.Minutes -> pluralStringResource(R.plurals.time_minutes_ago, r.n, r.n)
    is RelativeTime.Hours -> pluralStringResource(R.plurals.time_hours_ago, r.n, r.n)
    is RelativeTime.Days -> pluralStringResource(R.plurals.time_days_ago, r.n, r.n)
}

@Composable
private fun whenText(now: Long, then: Long) = stringResource(R.string.time_with_relative, formatWhen(then), relativeText(now, then))

@Composable
private fun StatusCard(label: String, value: String, detail: String?, tag: String, valueColor: androidx.compose.ui.graphics.Color = MaterialTheme.colorScheme.onSurface, mark: String = "") {
    Card(Modifier.fillMaxWidth().testTag(tag).semantics(mergeDescendants = true) {}, colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(label, style = MaterialTheme.typography.labelLarge)
            Text(mark + value, style = MaterialTheme.typography.headlineSmall, color = valueColor)
            detail?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
        }
    }
}

@Composable
private fun AttentionBanner(a: Attention, st: UiState) {
    val text = when (a) {
        Attention.PairingInvalid -> stringResource(R.string.attn_invalid)
        Attention.StorageUnavailable -> stringResource(R.string.attn_storage)
        Attention.PairingReset -> stringResource(R.string.attn_reset, formatTime(st.pairingResetMs))
        Attention.LimitsUnavailable -> stringResource(R.string.attn_limits_unavailable)
        Attention.LimitsReset -> stringResource(R.string.attn_limits_reset, formatTime(st.limitsResetMs))
        Attention.InboundDropped -> pluralStringResource(R.plurals.attn_inbound_dropped, st.inboundDroppedUnseen, st.inboundDroppedUnseen)
    }
    Card(Modifier.fillMaxWidth().testTag("main_banner"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
        Text(text, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer)
    }
}

// ---- settings pages ------------------------------------------------------------------------------------------------

@Composable fun SetupPage(e: SettingsEnv) = OnboardingScreen(e.hvm)

@Composable
fun HeartbeatPage(e: SettingsEnv) {
    HeartbeatSettingsBody(e.hb, e.hvm::setInterval, e.hvm::sendNow)
    ContactsSyncSection(e.hb, e.hvm::syncContactsNow)
    ReportedSims(e.hb)
}

@Composable
fun LimitsPage(e: SettingsEnv) {
    val state = e.state
    val vm = e.vm
    var hour by remember(state.limits) { mutableStateOf(state.limits.perHour.toString()) }
    var day by remember(state.limits) { mutableStateOf(state.limits.perDay.toString()) }
    var premium by remember(state.limits) { mutableStateOf(state.limits.premiumDeny) }
    var country by remember(state.limits) { mutableStateOf(state.limits.simCountryOnly) }
    state.limitsResetMs?.let { Text(stringResource(R.string.limits_reset, formatTime(it)), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("limits_reset")) }
    if (state.limitsUnavailable) Text(stringResource(R.string.limits_unavailable), color = MaterialTheme.colorScheme.error)
    Text(stringResource(R.string.limits_intro, SendLimiter.MAX_PARTS), style = MaterialTheme.typography.bodySmall)
    Column {
        Text(stringResource(R.string.limits_used), style = MaterialTheme.typography.labelMedium)
        Text(stringResource(R.string.limits_used_value, state.usage.hour, state.usage.day))
    }
    OutlinedTextField(hour, { hour = it.filter(Char::isDigit).take(4) }, singleLine = true, label = { Text(stringResource(R.string.limits_per_hour)) }, modifier = Modifier.fillMaxWidth().testTag("limit_hour"))
    OutlinedTextField(day, { day = it.filter(Char::isDigit).take(4) }, singleLine = true, label = { Text(stringResource(R.string.limits_per_day)) }, modifier = Modifier.fillMaxWidth().testTag("limit_day"))
    LabelledSwitch(stringResource(R.string.limits_premium), premium, "limit_premium") { premium = it }
    LabelledSwitch(stringResource(R.string.limits_country), country, "limit_country") { country = it }
    Button(onClick = { vm.saveLimits(hour.toIntOrNull(), day.toIntOrNull(), premium, country) }, modifier = Modifier.fillMaxWidth().testTag("limit_save")) { Text(stringResource(R.string.limits_save)) }
    state.lastLimit?.let {
        val d = limitText(it)
        Text(state.lastLimitMs?.let { t -> stringResource(R.string.limits_last_refused_at, d, formatTime(t)) } ?: stringResource(R.string.limits_last_refused, d), color = MaterialTheme.colorScheme.tertiary)
    }
}

@Composable
private fun limitText(detail: String) = when (detail) {
    "hour" -> stringResource(R.string.limit_hour)
    "day" -> stringResource(R.string.limit_day)
    "parts" -> stringResource(R.string.limit_parts, SendLimiter.MAX_PARTS)
    "premium" -> stringResource(R.string.limit_premium)
    "country" -> stringResource(R.string.limit_country)
    "country_unknown" -> stringResource(R.string.limit_country_unknown)
    else -> detail
}

/** The whole row (switch + text) is one toggleable element, so TalkBack reads the label with the state and the row is the touch target. */
@Composable
internal fun LabelledSwitch(label: String, checked: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag(tag).toggleable(value = checked, role = Role.Switch, onValueChange = onChange),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) { Switch(checked = checked, onCheckedChange = null); Text(label) }
}

@Composable
fun ServerPage(e: SettingsEnv, verify: VerifyViewModel = hiltViewModel()) {
    var confirm by remember { mutableStateOf(false) }
    val v by verify.ui.collectAsStateWithLifecycle()
    val host = remember(e.pairing.serverUrl) { runCatching { java.net.URI(e.pairing.serverUrl).host }.getOrNull() ?: e.pairing.serverUrl }
    LabeledValue(stringResource(R.string.server_host), host, "server_host")
    // "email (username)" from GET /api/v1/device/account (cached a day), the account id without an email, else the masked
    // `account.display` from register/heartbeat; an older server sends none.
    LabeledValue(stringResource(R.string.server_account), com.a42r.smsgateway.pairing.AccountLabel.of(e.pairing) ?: stringResource(R.string.server_account_unknown), "server_account")
    LabeledValue(stringResource(R.string.server_url), e.pairing.serverUrl, "server_url")

    Button(onClick = { verify.verify { e.hvm.refresh(); e.vm.refreshStatus() } }, enabled = !v.running, modifier = Modifier.fillMaxWidth().testTag("verify")) {
        Icon(Icons.Filled.Refresh, contentDescription = null); Text(stringResource(R.string.verify_button), Modifier.padding(start = 8.dp))
    }
    if (v.running) Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        CircularProgressIndicator(Modifier.heightIn(max = 24.dp)); Text(stringResource(R.string.verify_running))
    }
    v.checks?.let { checks ->
        Column(Modifier.testTag("verify_result"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(stringResource(R.string.verify_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            v.atMs?.let { Text(stringResource(R.string.verify_at, formatWhen(it)), style = MaterialTheme.typography.bodySmall) }
            checks.forEach { VerifyRow(it) }
        }
    }
    HorizontalDivider()
    OutlinedButton(onClick = { confirm = true }, modifier = Modifier.fillMaxWidth().testTag("unpair")) { Text(stringResource(R.string.unpair)) }
    e.state.unpairError?.let { Text(it, color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("unpair_error")) }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false },
        title = { Text(stringResource(R.string.unpair_title)) },
        text = { Text(stringResource(R.string.unpair_body)) },
        confirmButton = { TextButton(onClick = { confirm = false; e.vm.unpair() }) { Text(stringResource(R.string.unpair)) } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.cancel)) } },
    )
}

@Composable
private fun VerifyRow(c: VerifyCheck) {
    val name = stringResource(when (c.id) {
        VerifyCheck.Id.Reachable -> R.string.verify_reachable; VerifyCheck.Id.Registered -> R.string.verify_registered
        VerifyCheck.Id.Clock -> R.string.verify_clock; VerifyCheck.Id.Push -> R.string.verify_push
    })
    val result = stringResource(when (c.state) { VerifyCheck.State.Pass -> R.string.verify_pass; VerifyCheck.State.Fail -> R.string.verify_fail; VerifyCheck.State.Unknown -> R.string.verify_unknown })
    val hint = when (c.hint) {
        VerifyCheck.Hint.None -> null
        VerifyCheck.Hint.CheckConnection -> R.string.hint_check_connection; VerifyCheck.Hint.CheckClockThenRepair -> R.string.hint_check_clock_repair
        VerifyCheck.Hint.TryAgainLater -> R.string.hint_try_again; VerifyCheck.Hint.FixClock -> R.string.hint_fix_clock
        VerifyCheck.Hint.PushRetry -> R.string.hint_push_retry; VerifyCheck.Hint.PushRejected -> R.string.hint_push_rejected
        VerifyCheck.Hint.NotChecked -> R.string.hint_not_checked
        VerifyCheck.Hint.RemovedFromServer -> R.string.removed_from_server
    }
    Row(Modifier.fillMaxWidth().testTag("verify_${c.id.name}").semantics(mergeDescendants = true) { stateDescription = result }, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        // Icon plus word, never colour alone.
        Icon(when (c.state) { VerifyCheck.State.Pass -> Icons.Filled.Check; else -> Icons.Filled.Close }, contentDescription = null,
            tint = when (c.state) { VerifyCheck.State.Pass -> MaterialTheme.colorScheme.primary; VerifyCheck.State.Fail -> MaterialTheme.colorScheme.error; else -> MaterialTheme.colorScheme.outline })
        Column {
            Text(stringResource(R.string.verify_item, name, result), style = MaterialTheme.typography.titleSmall)
            hint?.let { Text(stringResource(it), style = MaterialTheme.typography.bodySmall) }
        }
    }
}

@Composable
fun AboutPage(e: SettingsEnv) {
    LabeledValue(stringResource(R.string.about_version), stringResource(R.string.version_display), "about_version")
    LabeledValue(stringResource(R.string.about_build_type), BuildConfig.BUILD_TYPE, "about_build_type")
    Text(stringResource(R.string.about_privacy_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
    Text(stringResource(R.string.about_privacy_body), style = MaterialTheme.typography.bodyMedium)
    Text(stringResource(R.string.about_docs_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
    Text(stringResource(R.string.about_docs_body), style = MaterialTheme.typography.bodyMedium)
    HorizontalDivider()
    Text(stringResource(R.string.diag_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
    val none = stringResource(R.string.diag_none)
    val st = e.state
    LabeledValue(stringResource(R.string.diag_last_doorbell), st.lastDoorbellMs?.let { formatWhen(it) } ?: stringResource(R.string.main_never), "diag_doorbell")
    LabeledValue(stringResource(R.string.diag_last_job), st.lastJobState?.let { j -> st.lastJobMs?.let { stringResource(R.string.diag_job_line, j, formatWhen(it)) } ?: j } ?: none, "diag_job")
    LabeledValue(stringResource(R.string.diag_last_error), st.error ?: none, "diag_error")
}

@Composable
private fun LabeledValue(label: String, value: String, tag: String) {
    Column(Modifier.testTag(tag).semantics(mergeDescendants = true) {}) {
        Text(label, style = MaterialTheme.typography.labelMedium)
        Text(value, style = MaterialTheme.typography.bodyLarge)
    }
}
