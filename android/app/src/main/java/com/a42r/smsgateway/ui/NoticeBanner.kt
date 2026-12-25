package com.a42r.smsgateway.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.a42r.smsgateway.R
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.notice.AccountNotice
import com.a42r.smsgateway.notice.NoticeStore
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.StateFlow
import javax.inject.Inject

/** Task 74b: the number-conflict banner on the main screen (shown until dismissed; works without the notification permission). */
@HiltViewModel
class NoticeViewModel @Inject constructor(private val store: NoticeStore, private val pairing: PairingStore) : ViewModel() {
    val banner: StateFlow<Long?> get() = store.banner
    fun host(): String? = AccountNotice.host(runCatching { pairing.load()?.serverUrl }.getOrNull())
    fun refresh() = store.refresh()
    fun dismiss() = store.dismiss()
}

@Composable
fun NumberConflictBanner(vm: NoticeViewModel = hiltViewModel()) {
    val banner by vm.banner.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refresh() }
    if (banner == null) return
    val host = vm.host()
    val text = if (host == null) stringResource(R.string.notice_number_conflict_generic) else stringResource(R.string.notice_number_conflict, host)
    val cd = stringResource(R.string.notice_dismiss_cd)
    Card(Modifier.fillMaxWidth().testTag("main_notice_number_conflict"), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onTertiaryContainer,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            TextButton(onClick = { vm.dismiss() }, modifier = Modifier.testTag("main_notice_dismiss").semantics { contentDescription = cd }) {
                Text(stringResource(R.string.notice_dismiss))
            }
        }
    }
}
