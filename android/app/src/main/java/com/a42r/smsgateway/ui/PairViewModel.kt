package com.a42r.smsgateway.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.sms.LimitConfig
import com.a42r.smsgateway.sms.LimitUsage
import com.a42r.smsgateway.sms.SendLimiter
import com.a42r.smsgateway.work.WorkScheduler
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.pairing.PairingError
import com.a42r.smsgateway.pairing.PairingFailure
import com.a42r.smsgateway.pairing.PairingRepository
import com.a42r.smsgateway.pairing.PairingSession
import com.a42r.smsgateway.pairing.PendingPairing
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

data class UiState(
    val pairing: Pairing? = null,
    val busy: Boolean = false,
    val error: String? = null,
    val notice: String? = null,
    /** null = not checked yet */
    val tokenPresent: Boolean? = null,
    /** Waiting for the user to confirm the server host (nothing has been changed on the phone yet). */
    val pending: PendingPairing? = null,
    val lastDoorbellMs: Long? = null,
    val lastJobState: String? = null,
    val lastJobMs: Long? = null,
    val pairingInvalid: Boolean = false,
    val smsPermission: Boolean = false,
    val limits: LimitConfig = LimitConfig(),
    val usage: LimitUsage = LimitUsage(0, 0),
    val lastLimit: String? = null,
    val lastLimitMs: Long? = null,
)

@HiltViewModel
class PairViewModel @Inject constructor(
    private val repo: PairingRepository,
    private val session: PairingSession,
    private val store: PairingStore,
    private val firebase: FirebaseBootstrap,
    private val gw: GatewayState,
    private val ledger: JobLedger,
    private val limiter: SendLimiter,
    private val heartbeatSettings: com.a42r.smsgateway.heartbeat.HeartbeatSettings,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    private val _state = MutableStateFlow(UiState(pairing = repo.current(), error = store.lastError).withStatus())
    val state: StateFlow<UiState> = _state.asStateFlow()

    init { refreshToken() }

    private fun UiState.withStatus() = copy(
        lastDoorbellMs = gw.lastDoorbellMs, lastJobState = gw.lastJobState, lastJobMs = gw.lastJobMs,
        pairingInvalid = gw.pairingInvalid,
        limits = limiter.config, usage = limiter.usage(), lastLimit = gw.lastLimit, lastLimitMs = gw.lastLimitMs,
        smsPermission = ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED,
    )

    /** Call from onResume and after a permission answer. */
    fun refreshStatus() = _state.update { it.withStatus() }

    fun noticeNoSimPermission() = _state.update { it.copy(notice = "Phone permission denied: this device is registered with no SIM numbers. You can grant it later in system settings and re-pair.") }
    fun reportError(msg: String) = _state.update { it.copy(error = msg) }

    /** A scanned QR code: parse and validate only, then ask the user to confirm the server. */
    fun scanned(json: String) {
        _state.update { it.copy(error = null, pending = null) }
        try { val p = session.prepareFromQr(json); _state.update { it.copy(pending = p) } }
        catch (e: PairingFailure) { _state.update { it.copy(error = describe(e)) } }
    }

    /** Manual pairing: host + 8-character code. Fetches the public bootstrap document over TLS, then asks to confirm. */
    fun manual(host: String, code: String) {
        _state.update { it.copy(busy = true, error = null, pending = null) }
        viewModelScope.launch {
            try { val p = session.prepareFromHostAndCode(host, code); _state.update { it.copy(busy = false, pending = p) } }
            catch (e: PairingFailure) { _state.update { it.copy(busy = false, error = describe(e)) } }
        }
    }

    fun cancelPending() { session.cancel(); _state.update { it.copy(pending = null) } }

    /** The user confirmed the host: only now is the old pairing wiped and the phone registered. */
    fun confirmPending() {
        _state.update { it.copy(busy = true, error = null, pending = null) }
        viewModelScope.launch {
            val result = try { session.confirm() } catch (e: IllegalStateException) { Result.failure(e) }
            result.onSuccess { p -> gw.pairingInvalid = false; startHeartbeats(); _state.update { it.copy(busy = false, pairing = p, error = null, tokenPresent = null).withStatus() }; refreshToken() }
                .onFailure { e -> _state.update { it.copy(busy = false, error = describe(e), pairing = repo.current()) } }
        }
    }

    fun saveLimits(perHour: Int?, perDay: Int?, premiumDeny: Boolean, simCountryOnly: Boolean) {
        val c = limiter.config
        limiter.config = LimitConfig(perHour ?: c.perHour, perDay ?: c.perDay, premiumDeny, simCountryOnly)
        refreshStatus()
    }

    fun smsPermissionAsked(): Boolean = gw.smsPermissionAsked
    fun markSmsPermissionAsked() { gw.smsPermissionAsked = true }

    fun unpair() {
        viewModelScope.launch {
            repo.unpair()
            WorkScheduler.cancelAll(context)
            ledger.clear()          // pending reports must never be flushed to a newly paired server
            gw.clear()
            _state.update { UiState(notice = "Unpaired on this phone. Remove the device in the web UI too.").withStatus() }
        }
    }

    /** A new pairing: report to the server at once and (re)start the periodic heartbeat with the phone's interval. */
    private fun startHeartbeats() {
        WorkScheduler.schedulePeriodicHeartbeat(context, heartbeatSettings.intervalS)
        WorkScheduler.enqueueHeartbeatNow(context)
    }

    private fun refreshToken() {
        val fcm = repo.current()?.fcm ?: return
        viewModelScope.launch {
            val ok = try { firebase.ensure(fcm); firebase.token().isNotEmpty() } catch (e: Exception) { false }
            _state.update { it.copy(tokenPresent = ok) }
        }
    }

    private fun describe(e: Throwable): String = when ((e as? PairingFailure)?.error) {
        PairingError.Expired -> "This pairing code has expired. Create a new one in the web UI."
        PairingError.CodeUsedOrExpired -> "This pairing code was already used or has expired. Create a new one in the web UI."
        PairingError.UnknownCode -> "The server does not recognise this pairing code."
        PairingError.BadSignature -> "The server rejected the request (bad signature or body)."
        PairingError.Network -> "Cannot reach the server. Check the connection and try again."
        PairingError.NoFcmOptions -> "This server has no push (Firebase) setup yet. Finish the Push wizard in its admin page, then create a new code."
        PairingError.FcmFailed -> "Could not get a push token from Google (${e.message}). Check Google Play services and connectivity."
        PairingError.InvalidPayload -> "That is not a valid pairing code (${e.message})."
        PairingError.InvalidServerUrl -> "${e.message}."
        PairingError.NoPlayServices -> "Google Play services is missing or out of date, so push notifications cannot work on this phone."
        PairingError.RateLimited -> "Too many attempts. " + ((e as PairingFailure).retryAfterS?.let { "Try again in about ${(it + 59) / 60} minute(s)." } ?: "Wait a while and try again.")
        PairingError.SaveFailed -> e.message ?: "The pairing could not be stored."
        else -> e.message ?: "Pairing failed."
    }
}
