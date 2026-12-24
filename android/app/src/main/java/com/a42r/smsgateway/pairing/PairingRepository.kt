package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import com.a42r.smsgateway.data.JobLedger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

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
    suspend fun pair(payload: PairingPayload, code: String? = null): Result<Pairing> = mutex.withLock { pairLocked(payload, code) }

    private suspend fun pairLocked(payload: PairingPayload, code: String?): Result<Pairing> {
        try {
            // Unreadable-for-now storage is not "unpaired": wiping or registering now could orphan a device that is still paired.
            if (!store.available) throw PairingFailure(PairingError.StorageUnavailable,
                "Secure storage on this phone is not available right now (it may still be starting up). Wait a minute and try again.")
            if (payload.expires != null && payload.expires <= nowSeconds()) throw PairingFailure(PairingError.Expired, "Pairing code has expired")
            val proof = code?.trim()?.takeIf { it.isNotEmpty() } ?: payload.token
                ?: throw PairingFailure(PairingError.InvalidPayload, "No pairing token or code")
            val fcm = effectiveFcm(payload) ?: throw PairingFailure(PairingError.NoFcmOptions, "This server has not set up push (no FCM options in the pairing code)")
            if (!playServices()) throw PairingFailure(PairingError.NoPlayServices, "Google Play services is missing or out of date, so push notifications cannot work on this phone")
            wipe()
            val pubPem = try { signer.generate() } catch (e: Exception) {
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
                signature = signer.sign("$fcmToken|$proof".toByteArray()),
                name = deviceName, sims = sims.read(), model = model,
                hardwareId = try { hardwareId.get() } catch (e: Exception) { null },
            )
            val r = api.register(payload.serverUrl, req)
            val pairing = Pairing(r.deviceId, r.deviceAuth, r.pushKeyB64, payload.serverUrl, payload.serverPublicKeyPem, fcm, fcmToken, r.accountDisplay)
            saveOrExplain(pairing)
            store.lastError = null
            return Result.success(pairing.copy(repaired = r.repaired))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val f = e as? PairingFailure ?: PairingFailure(PairingError.Server, e.message ?: "Pairing failed", e)
            if (f.error !in NO_WIPE) runCatching { wipe() }       // nothing half-paired stays behind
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

    /** Local wipe; the server-side unpair happens from the web UI. */
    suspend fun unpair() = mutex.withLock { wipe() }

    /**
     * The server removed this phone (unpair push, or 401 device_unknown/device_revoked): wipe like Unpair does (pairing, ledger, work,
     * FCM token state; the limits store is untouched) and leave the "removed from the server" message for the unpaired screen.
     * Only if [deviceId] is still the paired device, so a late answer can never wipe a newer pairing; a second call finds nothing to do.
     */
    suspend fun removedByServer(deviceId: String): Boolean = mutex.withLock {
        if (store.load()?.deviceId != deviceId) return false
        wipe()
        state?.let { it.clear(); it.removedFromServer = true }
        true
    }

    override suspend fun onDeviceGone(deviceId: String) { removedByServer(deviceId) }

    /** Every wipe path (unpair, re-pair, a failed pairing) forgets the old pairing's work and pending reports too. */
    private suspend fun wipe() {
        runCatching { cancelWork() }
        runCatching { forgetContacts() }
        try { forgetInbound() } catch (e: CancellationException) { throw e } catch (e: Exception) { /* rows of another pairing are never uploaded anyway */ }
        runCatching { ledger?.clear() }
        // After a process restart the named app may not be live yet; bring it up so its token can be deleted.
        store.load()?.fcm?.let { runCatching { firebase.ensure(it) } }
        runCatching { firebase.release() }
        signer.delete()
        store.clear()
    }

    private companion object {
        val NO_WIPE = setOf(PairingError.StorageUnavailable, PairingError.InvalidPayload, PairingError.Expired, PairingError.NoFcmOptions, PairingError.NoPlayServices, PairingError.InvalidServerUrl)
    }
}
