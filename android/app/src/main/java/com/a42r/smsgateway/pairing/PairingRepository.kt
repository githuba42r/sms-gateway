package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.CancellationException

/** One pairing per install; pairing again wipes the old key, token and stored state first. */
class PairingRepository(
    private val api: PairingApi,
    private val signer: DeviceSigner,
    private val firebase: FirebaseBootstrap,
    private val store: PairingStore,
    private val sims: SimReader,
    private val deviceName: String,
    private val model: String,
    private val nowSeconds: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    fun current(): Pairing? = store.load()

    /**
     * [code] (8-char one-time code) replaces the QR token as the proof when given;
     * the payload still supplies server URL, server key and FCM options.
     */
    suspend fun pair(payload: PairingPayload, code: String? = null): Result<Pairing> {
        try {
            if (payload.expires <= nowSeconds()) throw PairingFailure(PairingError.Expired, "Pairing code has expired")
            val fcm = payload.fcm ?: throw PairingFailure(PairingError.NoFcmOptions, "This server has not set up push (no FCM options in the pairing code)")
            wipe()
            val pubPem = try { signer.generate() } catch (e: Exception) {
                throw PairingFailure(PairingError.KeyFailed, "Could not create the device key", e)
            }
            val fcmToken = try {
                firebase.ensure(fcm); firebase.token()
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                throw PairingFailure(PairingError.FcmFailed, "Could not get an FCM token: ${e.message}", e)
            }
            val proof = code?.trim()?.takeIf { it.isNotEmpty() } ?: payload.token
            val req = RegisterRequest(
                token = if (code.isNullOrBlank()) proof else null,
                code = if (code.isNullOrBlank()) null else proof,
                fcmToken = fcmToken, devicePubkey = pubPem,
                signature = signer.sign("$fcmToken|$proof".toByteArray()),
                name = deviceName, sims = sims.read(), model = model,
            )
            val r = api.register(payload.serverUrl, req)
            val pairing = Pairing(r.deviceId, r.deviceAuth, r.pushKeyB64, payload.serverUrl, payload.serverPublicKeyPem, fcm)
            store.save(pairing)
            store.lastError = null
            return Result.success(pairing)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val f = e as? PairingFailure ?: PairingFailure(PairingError.Server, e.message ?: "Pairing failed", e)
            if (f.error != PairingError.InvalidPayload && f.error != PairingError.Expired && f.error != PairingError.NoFcmOptions) {
                runCatching { wipe() }       // nothing half-paired stays behind
            }
            store.lastError = f.message
            return Result.failure(f)
        }
    }

    /** Local wipe; the server-side unpair happens from the web UI. */
    suspend fun unpair() { wipe() }

    private suspend fun wipe() {
        // After a process restart the named app may not be live yet; bring it up so its token can be deleted.
        store.load()?.fcm?.let { runCatching { firebase.ensure(it) } }
        runCatching { firebase.release() }
        signer.delete()
        store.clear()
    }
}
