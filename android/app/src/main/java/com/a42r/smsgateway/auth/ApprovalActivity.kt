package com.a42r.smsgateway.auth

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.mutableStateOf
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.ui.ApprovalScreen
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import javax.inject.Inject

/** Everything the approval screen needs, from the Hilt graph. */
class ApprovalDeps @Inject constructor(
    val store: AuthRequestStore, val inbox: AuthInbox, val sender: AuthDecisionSender, val api: GatewayApi,
    val settings: PhoneAuthSettings, val pairing: PairingStore,
)

/** Retained across rotation: one [ApprovalViewModel] per request id (a new notification tap for another rid gets a fresh one). */
class ApprovalHolder : ViewModel() {
    private val byRid = HashMap<String, ApprovalViewModel>()

    fun controllerFor(rid: String, deps: ApprovalDeps, deviceSecure: () -> Boolean): ApprovalViewModel = byRid.getOrPut(rid) {
        ApprovalViewModel(rid, deps.store, deps.inbox, deps.sender, view = { r -> withContext(Dispatchers.IO) { deps.api.authView(r) } },
            requireFingerprint = { deps.settings.requireFingerprint }, deviceSecure = deviceSecure, scope = viewModelScope).also { it.start() }
    }
}

/**
 * The approval screen (§5.1). Opened by the notification (extra `rid` only; the ring itself is read from [AuthRequestStore], so it is
 * re-created the same way after process death) or by the main screen's "Review" card. Not exported.
 */
@AndroidEntryPoint
class ApprovalActivity : ComponentActivity() {
    @Inject lateinit var deps: ApprovalDeps
    private val holder: ApprovalHolder by viewModels()
    private val rid = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The number and the choices must not reach screenshots, screen recording or the recents thumbnail.
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        enableEdgeToEdge()
        rid.value = ridOf(intent)
        setContent {
            MaterialTheme(colorScheme = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()) {
                Surface {
                    val r = rid.value
                    val vm = r?.let { holder.controllerFor(it, deps) { deviceSecure(this) } }
                    ApprovalScreen(vm, host = AuthNotificationPolicy.host(runCatching { deps.pairing.load()?.serverUrl }.getOrNull()),
                        account = runCatching { deps.pairing.load()?.accountDisplay }.getOrNull(), onClose = { finish() })
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        ridOf(intent)?.let { rid.value = it }
    }

    private fun ridOf(i: Intent?): String? = i?.getStringExtra(AuthNotificationPolicy.EXTRA_RID)?.takeIf { AuthRingParser.ID.matches(it) }

    companion object {
        fun intent(c: Context, rid: String): Intent = Intent(c, ApprovalActivity::class.java)
            .putExtra(AuthNotificationPolicy.EXTRA_RID, rid)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }
}
