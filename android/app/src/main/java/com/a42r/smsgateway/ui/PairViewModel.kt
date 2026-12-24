package com.a42r.smsgateway.ui

import android.util.Log
import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.pairing.PairingError
import com.a42r.smsgateway.pairing.PairingFailure
import com.a42r.smsgateway.pairing.PairingPayload
import com.a42r.smsgateway.pairing.PairingRepository
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import javax.inject.Inject

data class UiState(
    val pairing: Pairing? = null,
    val busy: Boolean = false,
    val error: String? = null,
    val notice: String? = null,
    /** null = not checked yet */
    val tokenPresent: Boolean? = null,
    val devResult: String? = null,
    val lastDoorbellMs: Long? = null,
    val lastJobState: String? = null,
    val lastJobMs: Long? = null,
    val pairingInvalid: Boolean = false,
    val smsPermission: Boolean = false,
)

@HiltViewModel
class PairViewModel @Inject constructor(
    private val repo: PairingRepository,
    private val store: PairingStore,
    private val firebase: FirebaseBootstrap,
    private val signer: com.a42r.smsgateway.device.DeviceSigner,
    private val gw: GatewayState,
    @ApplicationContext private val context: Context,
) : ViewModel() {
    private val _state = MutableStateFlow(UiState(pairing = repo.current(), error = store.lastError).withStatus())
    val state: StateFlow<UiState> = _state.asStateFlow()

    init { refreshToken() }

    private fun UiState.withStatus() = copy(
        lastDoorbellMs = gw.lastDoorbellMs, lastJobState = gw.lastJobState, lastJobMs = gw.lastJobMs,
        pairingInvalid = gw.pairingInvalid,
        smsPermission = ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED,
    )

    /** Call from onResume and after a permission answer. */
    fun refreshStatus() = _state.update { it.withStatus() }

    fun noticeNoSimPermission() = _state.update { it.copy(notice = "Phone permission denied: this device is registered with no SIM numbers. You can grant it later in system settings and re-pair.") }
    fun reportError(msg: String) = _state.update { it.copy(error = msg) }

    fun pair(json: String, code: String? = null) {
        _state.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            val result = try {
                repo.pair(PairingPayload.parse(json), code)
            } catch (e: PairingFailure) { Result.failure(e) }
            result.onSuccess { p -> gw.pairingInvalid = false; _state.update { it.copy(busy = false, pairing = p, error = null, tokenPresent = null) }; refreshToken() }
                .onFailure { e -> _state.update { it.copy(busy = false, error = describe(e), pairing = repo.current()) } }
        }
    }

    fun unpair() {
        viewModelScope.launch {
            repo.unpair()
            gw.clear()
            _state.update { UiState(notice = "Unpaired on this phone. Remove the device in the web UI too.").withStatus() }
        }
    }

    private fun refreshToken() {
        val fcm = repo.current()?.fcm ?: return
        viewModelScope.launch {
            val ok = try { firebase.ensure(fcm); firebase.token().isNotEmpty() } catch (e: Exception) { false }
            _state.update { it.copy(tokenPresent = ok) }
        }
    }

    /** Debug only: init the named app from the `fcm` block of pasted JSON and log a token. Never contacts a server. */
    fun devProbe(json: String) {
        viewModelScope.launch {
            val msg = try {
                val root = Json.parseToJsonElement(json).jsonObject
                val f = (root["fcm"] ?: root).jsonObject
                fun s(k: String) = f[k]!!.let { (it as kotlinx.serialization.json.JsonPrimitive).content }
                val opts = FcmOptions(s("projectId"), s("applicationId"), s("apiKey"), s("gcmSenderId"))
                firebase.ensure(opts)
                val t = firebase.token()
                // project-switch probe (spike question d): options change -> deleteToken + deleteApp + re-init
                try { firebase.ensure(opts.copy(projectId = opts.projectId + "-x")); firebase.token() } catch (e: Exception) {
                    Log.i("GwFcm", "switch: token on altered options failed as expected (${e.javaClass.simpleName})")
                }
                firebase.ensure(opts)
                val t2 = firebase.token(); Log.i("GwFcm", "switch: token after switching back ${t2.take(8)}… hash=${t2.hashCode()} (before ${t.take(8)}…); tokenHash before=${t.hashCode()}")
                selfTest()
                "FCM token obtained: ${t.take(8)}…".also { Log.i("GwFcm", it) }
            } catch (e: Exception) {
                "Dev probe failed: ${e.javaClass.simpleName}: ${e.message}".also { Log.e("GwFcm", it) }
            }
            _state.update { it.copy(devResult = msg) }
        }
    }

    /** Debug only: Keystore signature round-trip and encrypted-store round-trip (skipped if paired). */
    private fun selfTest() {
        if (repo.current() != null) { Log.i("GwFcm", "selfTest skipped: paired"); return }
        val pem = signer.generate()
        val sig = signer.sign("tok|abc".toByteArray())
        val der = java.util.Base64.getMimeDecoder().decode(pem.lines().filter { !it.startsWith("-----") }.joinToString(""))
        val pub = java.security.KeyFactory.getInstance("EC").generatePublic(java.security.spec.X509EncodedKeySpec(der))
        val ok = java.security.Signature.getInstance("SHA256withECDSA").run {
            initVerify(pub); update("tok|abc".toByteArray()); verify(java.util.Base64.getDecoder().decode(sig))
        }
        signer.delete()
        Log.i("GwFcm", "selfTest keystore: signature verifies=$ok pemBytes=${der.size} keyDeleted=${!signer.hasKey()}")
        val probe = Pairing("d", "a", "p", "https://x", "pem", null)
        store.save(probe); val back = store.load(); store.clear()
        Log.i("GwFcm", "selfTest store: roundTrip=${back == probe} cleared=${store.load() == null}")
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
        else -> e.message ?: "Pairing failed."
    }
}
