package com.a42r.smsgateway.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.data.GatewayState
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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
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
    /** Set when the encrypted pairing store had to be reset (its data could not be decrypted any more). */
    val pairingResetMs: Long? = null,
    /** Set when the encrypted limits store had to be reset: the limits are back to their defaults. */
    val limitsResetMs: Long? = null,
    /** Secure storage cannot be opened right now (nothing was deleted): do not offer pairing. */
    val storageUnavailable: Boolean = false,
    val limitsUnavailable: Boolean = false,
    /** The server removed this phone (unpair push or device_unknown/device_revoked): the unpaired screen says so. */
    val removedFromServer: Boolean = false,
    /** Task 17: newest received SMS (time + upload state only) and the unacknowledged count dropped by the outbox cap. */
    val lastInbound: com.a42r.smsgateway.sms.LastInbound? = null,
    val inboundDroppedUnseen: Int = 0,
    /** The first read of the (encrypted) stores has not finished yet: the screen shows a spinner, never the pairing screen. */
    val loading: Boolean = false,
    /** Unpair was refused (secure storage unreadable): nothing was changed. Shown under the Unpair button. */
    val unpairError: String? = null,
)

@HiltViewModel
class PairViewModel @Inject constructor(
    private val repo: PairingRepository,
    private val session: PairingSession,
    private val store: PairingStore,
    private val firebase: FirebaseBootstrap,
    private val gw: GatewayState,
    private val limiter: SendLimiter,
    private val heartbeatSettings: com.a42r.smsgateway.heartbeat.HeartbeatSettings,
    private val contacts: com.a42r.smsgateway.contacts.ContactsCoordinator,
    private val inbound: com.a42r.smsgateway.sms.InboundStatusStore,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    // The first Keystore / Tink open of the process can block (right after boot): never on the main thread.
    private val _state = MutableStateFlow(UiState(loading = true))
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            withContext(Dispatchers.IO) {
                val pairing = repo.current(); val error = store.lastError
                _state.update { it.copy(loading = false, pairing = pairing, error = it.error ?: error).withStatus() }
            }
            refreshToken()
        }
    }

    private fun UiState.withStatus() = copy(
        lastDoorbellMs = gw.lastDoorbellMs, lastJobState = gw.lastJobState, lastJobMs = gw.lastJobMs,
        pairingInvalid = gw.pairingInvalid, removedFromServer = gw.removedFromServer,
        lastInbound = inbound.lastInbound(), inboundDroppedUnseen = inbound.droppedUnseen,
        limits = limiter.config, usage = limiter.usage(), lastLimit = gw.lastLimit, lastLimitMs = gw.lastLimitMs,
        pairingResetMs = gw.storageResetMs("pairing"), limitsResetMs = gw.storageResetMs("limits"),
        storageUnavailable = !store.available, limitsUnavailable = !limiter.available,
        smsPermission = ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED,
    )

    /** Call from onResume and after a permission answer. */
    fun refreshStatus() {
        viewModelScope.launch(Dispatchers.IO) {
            // A background wipe (unpair push, device removed) leaves nothing stored: follow the store, unless it merely cannot be read now.
            val available = store.available
            val current = repo.current()
            _state.update { if (it.loading) it else it.copy(pairing = if (available) current else (it.pairing ?: current)).withStatus() }
        }
    }

    fun noticeNoSimPermission() = _state.update { it.copy(notice = "Phone permission denied: this device is registered with no SIM numbers. You can grant it later in system settings and re-pair.") }
    fun reportError(msg: String) = _state.update { it.copy(error = msg) }

    /** A scanned QR code: parse and validate only, then ask the user to confirm the server. */
    fun scanned(text: String) {
        _state.update { it.copy(busy = true, error = null, pending = null) }
        viewModelScope.launch {
            try { val p = session.prepareFromQrText(text); _state.update { it.copy(busy = false, pending = p) } }
            catch (e: PairingFailure) { _state.update { it.copy(busy = false, error = describe(e)) } }
        }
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
        // A double tap (or a tap while a pairing runs) is ignored: there must be something to confirm and nothing in progress.
        if (session.pending == null || _state.value.busy) return
        _state.update { it.copy(busy = true, error = null, pending = null) }
        viewModelScope.launch {
            val result = try { session.confirm() } catch (e: IllegalStateException) { Result.failure(e) }     // the repository runs on IO
            withContext(Dispatchers.IO) {
                result.onSuccess { p -> gw.pairingInvalid = false; gw.removedFromServer = false; gw.clearStorageReset("pairing"); startHeartbeats(); _state.update { it.copy(busy = false, pairing = p, error = null, tokenPresent = null, notice = if (p.repaired) REPAIRED_NOTICE else null).withStatus() } }
                    .onFailure { e -> val current = repo.current(); _state.update { it.copy(busy = false, error = describe(e), pairing = current) } }
            }
            if (result.isSuccess) refreshToken()
        }
    }

    fun saveLimits(perHour: Int?, perDay: Int?, premiumDeny: Boolean, simCountryOnly: Boolean) {
        viewModelScope.launch(Dispatchers.IO) {          // an encrypted-store write
            val c = limiter.config
            val ok = limiter.saveConfig(LimitConfig(perHour ?: c.perHour, perDay ?: c.perDay, premiumDeny, simCountryOnly))
            if (ok) gw.clearStorageReset("limits")
            _state.update { it.copy(notice = if (ok) "Limits saved." else "The limits could not be saved (secure storage is not writable right now). Sending stays blocked until it is.").withStatus() }
        }
    }

    fun smsPermissionAsked(): Boolean = gw.smsPermissionAsked
    fun markSmsPermissionAsked() { gw.smsPermissionAsked = true }

    fun unpair() {
        viewModelScope.launch {
            // NonCancellable: leaving the screen mid-wipe must not leave a half-unpaired phone. Off the main thread (Keystore, encrypted store).
            _state.update { it.copy(unpairError = null) }
            withContext(NonCancellable + Dispatchers.IO) {
                // Also cancels queued work and clears the job ledger (every wipe path does). Refused while secure storage is unreadable.
                repo.unpair()
                    .onSuccess { gw.clear(); _state.update { UiState(notice = "Unpaired on this phone. Remove the device in the web UI too.").withStatus() } }
                    .onFailure { e -> _state.update { it.copy(unpairError = describe(e)).withStatus() } }
            }
        }
    }

    /** A new pairing: report to the server at once and (re)start the periodic heartbeat with the phone's interval. */
    private fun startHeartbeats() {
        WorkScheduler.schedulePeriodicHeartbeat(context, heartbeatSettings.intervalS)
        WorkScheduler.enqueueHeartbeatNow(context)
        contacts.onPaired()          // syncs contacts at once only if READ_CONTACTS is already granted
    }

    private fun refreshToken() {
        viewModelScope.launch {
            val fcm = withContext(Dispatchers.IO) { repo.current()?.fcm } ?: return@launch
            val ok = try { firebase.ensure(fcm); firebase.token().isNotEmpty() } catch (e: Exception) { false }
            _state.update { it.copy(tokenPresent = ok) }
        }
    }

    private companion object { const val REPAIRED_NOTICE = "Re-paired existing device" }

    private fun describe(e: Throwable): String = PairErrors.describe(e)
}

/** Pairing failures in words for the pairing screen. Pure: unit tested. */
object PairErrors {
    fun describe(e: Throwable): String = when ((e as? PairingFailure)?.error) {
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
        PairingError.StorageUnavailable -> e.message ?: "Secure storage is not available right now. Try again in a minute."
        else -> e.message ?: "Pairing failed."
    }
}
