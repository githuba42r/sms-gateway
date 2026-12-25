package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.data.JobLedger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlin.coroutines.CoroutineContext

/** One pairing per install; pairing again wipes the old key, token and stored state first (only after the user confirmed). */
class PairingRepository(
    private val api: PairingApi,
    private val signer: DeviceSigner,
    private val firebase: FirebaseBootstrap,
    private val store: PairingStore,
    private val sims: SimReader,
    private val deviceName: String,
    private val model: String,
    private val nowSeconds: () -> Long = { System.currentTimeMillis() / 1000 },
    /** Build-time default Firebase options (empty = none). The payload's `fcm` block overrides it. */
    private val defaultFcm: FcmOptions? = null,
    private val playServices: () -> Boolean = { true },
    /** Forgotten on every wipe: pending reports and queued work belong to the old pairing and must never reach a new server. */
    private val ledger: JobLedger? = null,
    private val cancelWork: () -> Unit = {},
    /** The opaque per-install id sent at registration (see [HardwareId]); null = none. Never logged. */
    private val hardwareId: HardwareIdSource = HardwareIdSource { null },
    /** Plain operational state: cleared on [removedByServer] so the next pairing starts clean, then told why the phone is unpaired. */
    private val state: com.a42r.smsgateway.data.GatewayState? = null,
    /** Contacts sync state (counts and times) belongs to the old pairing: forgotten on every wipe. */
    private val forgetContacts: () -> Unit = {},
    /** The inbound outbox (message content), its ledger and the history progress belong to the old pairing: cleared on every wipe. */
    private val forgetInbound: suspend () -> Unit = {},
    /** Phone sign-in requests and their notifications belong to the old pairing: forgotten on every wipe. */
    private val forgetAuth: () -> Unit = {},
    private val appScope: kotlinx.coroutines.CoroutineScope? = null,
    /**
     * Where pairing, unpairing and a server removal run: key generation (StrongBox can take seconds), signing and the encrypted-store
     * writes never run on the caller's (often the main) thread. Tests pass EmptyCoroutineContext to stay on virtual time.
     */
    private val io: CoroutineContext = Dispatchers.IO,
) : com.a42r.smsgateway.net.DeviceGoneHandler {
    /** One pairing operation at a time (a double tap on Confirm must not run two wipe/register sequences concurrently). */
    private val mutex = Mutex()

    fun current(): Pairing? = store.load()

    /** The Firebase options that would be used for [payload]: its own `fcm` block, else the build default, else none. */
    fun effectiveFcm(payload: PairingPayload): FcmOptions? = payload.fcm ?: defaultFcm

    /**
     * [code] (8-char one-time code) replaces the QR token as the proof when given.
     * Call only after the user confirmed the server host (see [PairingSession]).
     */
    suspend fun pair(payload: PairingPayload, code: String? = null): Result<Pairing> = withContext(io) { mutex.withLock { pairLocked(payload, code) } }

    private suspend fun pairLocked(payload: PairingPayload, code: String?): Result<Pairing> {
        var wiped = false
        try {
            // Unreadable-for-now storage is not "unpaired": wiping or registering now could orphan a device that is still paired.
            if (!store.available) throw PairingFailure(PairingError.StorageUnavailable, STORAGE_UNAVAILABLE)
            if (payload.expires != null && payload.expires <= nowSeconds()) throw PairingFailure(PairingError.Expired, "Pairing code has expired")
            val proof = code?.trim()?.takeIf { it.isNotEmpty() } ?: payload.token
                ?: throw PairingFailure(PairingError.InvalidPayload, "No pairing token or code")
            val fcm = effectiveFcm(payload) ?: throw PairingFailure(PairingError.NoFcmOptions, "This server has not set up push (no FCM options in the pairing code)")
            if (!playServices()) throw PairingFailure(PairingError.NoPlayServices, "Google Play services is missing or out of date, so push notifications cannot work on this phone")
            // The Keystore must be able to make a key BEFORE the old pairing is wiped (an Error such as NoSuchMethodError too).
            try { signer.preflight() } catch (e: Throwable) {
                throw PairingFailure(PairingError.KeyFailed, "Could not create the device key", e)
            }
            wiped = true
            wipe()
            val pubPem = try { signer.generate() } catch (e: Throwable) {
                throw PairingFailure(PairingError.KeyFailed, "Could not create the device key", e)
            }
            val fcmToken = try {
                firebase.ensure(fcm); firebase.token()
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                throw PairingFailure(PairingError.FcmFailed, "Could not get an FCM token: ${e.message}", e)
            }
            val usesCode = !code.isNullOrBlank()
            val req = RegisterRequest(
                token = if (usesCode) null else proof, code = if (usesCode) proof else null,
                fcmToken = fcmToken, devicePubkey = pubPem,
                signature = try { signer.sign("$fcmToken|$proof".toByteArray()) } catch (e: Throwable) {
                    throw PairingFailure(PairingError.KeyFailed, "Could not sign with the device key", e)
                },
                name = deviceName, sims = sims.read(), model = model,
                hardwareId = try { hardwareId.get() } catch (e: Exception) { null },
            )
            val r = api.register(payload.serverUrl, req)
            val pairing = Pairing(r.deviceId, r.deviceAuth, r.pushKeyB64, payload.serverUrl, payload.serverPublicKeyPem, fcm, fcmToken, r.accountDisplay)
            saveOrExplain(pairing)
            runCatching { state?.pairedDeviceId = pairing.deviceId }      // non-secret copy for SMS intake while the Keystore is busy
            store.lastError = null
            return Result.success(pairing.copy(repaired = r.repaired))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val f = e as? PairingFailure ?: PairingFailure(PairingError.Server, e.message ?: "Pairing failed", e)
            // Nothing half-paired stays behind; a failure before the wipe (checks, the key preflight) leaves the old pairing as it was.
            if (wiped && f.error !in NO_WIPE) runCatching { wipe() }
            runCatching { store.lastError = f.message }
            return Result.failure(f)
        }
    }

    /** The server already created the device: if we cannot keep the credentials, name it so the user can delete it. */
    private fun saveOrExplain(p: Pairing) {
        try { store.save(p); return } catch (e: Exception) { /* retry once */ }
        try { store.save(p) } catch (e: Exception) {
            throw PairingFailure(PairingError.SaveFailed,
                "The server registered this phone as device ${p.deviceId} but the phone could not store the pairing. " +
                    "Delete device ${p.deviceId} in the server's web UI (Devices), then pair again.", e)
        }
    }

    /**
     * Local wipe; the server-side unpair happens from the web UI. Finishes even if the caller (a ViewModel scope) is cancelled.
     * Refused (nothing touched) while secure storage cannot be opened: the pairing could not be removed, and deleting the device key
     * alone would leave a saved pairing that can never sign again.
     */
    suspend fun unpair(): Result<Unit> = withContext(io) {
        mutex.withLock {
            if (!runCatching { store.available }.getOrDefault(false)) return@withLock Result.failure(PairingFailure(PairingError.StorageUnavailable, STORAGE_UNAVAILABLE))
            wipe(); Result.success(Unit)
        }
    }

    /**
     * The server removed this phone (unpair push, or 401 device_unknown/device_revoked): wipe like Unpair does (pairing, ledger, work,
     * FCM token state; the limits store is untouched) and leave the "removed from the server" message for the unpaired screen.
     * Only if [deviceId] is still the paired device, so a late answer can never wipe a newer pairing; a second call finds nothing to do.
     *
     * This often runs INSIDE a WorkManager worker (a 401 seen by an upload) whose job the work cancel stops: the whole wipe is
     * NonCancellable and the work cancel comes last. With an [appScope] (the app's) only the local part runs here (milliseconds:
     * the doorbell's FCM thread is never held by network I/O); the FCM token deletion and the work cancel follow in the background.
     */
    suspend fun removedByServer(deviceId: String): Boolean = withContext(io) { mutex.withLock {
        withContext(NonCancellable) {
            if (runCatching { store.load()?.deviceId }.getOrNull() != deviceId) return@withContext false
            val old = wipeLocal()
            runCatching { state?.let { it.clear(); it.removedFromServer = true } }
            val scope = appScope
            if (scope == null) wipeRemote(old) else background = scope.launch {
                mutex.withLock {
                    // A pairing made meanwhile already released the old app and cancelled the old work in its own wipe.
                    withContext(NonCancellable) { if (runCatching { store.load() }.getOrNull() == null) wipeRemote(old) }
                }
            }
            true
        }
    } }

    override suspend fun onDeviceGone(deviceId: String) { removedByServer(deviceId) }

    @Volatile private var background: Job? = null

    /** Tests: waits for the background part of the last [removedByServer]. */
    internal suspend fun awaitBackgroundWipe() { background?.join() }

    /** Every wipe path (unpair, re-pair, a failed pairing) forgets the old pairing's work and pending reports too. */
    private suspend fun wipe() = withContext(NonCancellable) { wipeRemote(wipeLocal()) }

    /**
     * The phone is unpaired after the FIRST step (one write); every later step is best effort and none can stop the others.
     * Returns the old pairing's Firebase options (read before the store is cleared) for [wipeRemote].
     */
    private suspend fun wipeLocal(): FcmOptions? {
        val fcm = runCatching { store.load()?.fcm }.getOrNull()
        runCatching { state?.pairedDeviceId = null }
        val cleared = runCatching { store.clear() }.getOrDefault(false)
        // The key goes only with the pairing: a pairing left saved (the write failed) must still be able to sign, or be wiped later.
        if (cleared || runCatching { store.load() }.getOrNull() == null) runCatching { signer.delete() }
        data.forget()
        return fcm
    }

    /** FCM token + named app (network, bounded), then the queued work LAST: it may cancel the worker this runs in. */
    private suspend fun wipeRemote(fcm: FcmOptions?) {
        withTimeoutOrNull(FCM_RELEASE_TIMEOUT_MS) {
            // After a process restart the named app may not be live yet; bring it up so its token can be deleted.
            fcm?.let { try { firebase.ensure(it) } catch (e: Exception) { /* nothing to release then */ } }
            try { firebase.release() } catch (e: Exception) { /* offline or SDK error: the app is gone with the process anyway */ }
        }
        runCatching { cancelWork() }
    }

    private val data = PairingDataWiper(ledger, forgetContacts, forgetInbound, state, forgetAuth)

    private companion object {
        const val FCM_RELEASE_TIMEOUT_MS = 10_000L
        const val STORAGE_UNAVAILABLE = "Secure storage on this phone is not available right now (it may still be starting up). Wait a minute and try again."
        val NO_WIPE = setOf(PairingError.StorageUnavailable, PairingError.InvalidPayload, PairingError.Expired, PairingError.NoFcmOptions, PairingError.NoPlayServices, PairingError.InvalidServerUrl)
    }
}
