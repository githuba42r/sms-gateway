package com.a42r.smsgateway.debug

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import java.io.File

@EntryPoint
@InstallIn(SingletonComponent::class)
interface DebugProbeEntryPoint {
    fun store(): PairingStore
    fun bootstrap(): FirebaseBootstrap
    fun signer(): DeviceSigner
}

/**
 * DEBUG BUILDS ONLY (src/debug: the release APK contains none of this, see the `checkReleaseHasNoDebugCode` Gradle task).
 *
 *   adb shell run-as com.a42r.smsgateway sh -c 'cat > files/dev-fcm.json' < local-dev-pairing.json
 *   adb shell am broadcast -n com.a42r.smsgateway/.debug.DebugFcmProbeReceiver
 *
 * Initialises the named Firebase app from the `fcm` block of that file, logs a token prefix, exercises the options switch and
 * a Keystore / encrypted-store round trip. Log only, contacts no server. SKIPPED when a pairing exists, and it never switches
 * a paired device's Firebase options.
 */
class DebugFcmProbeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ep = EntryPointAccessors.fromApplication(context.applicationContext, DebugProbeEntryPoint::class.java)
        if (ep.store().load() != null) { Log.i(TAG, "probe skipped: this phone is paired"); return }
        val file = File(context.filesDir, "dev-fcm.json").takeIf { it.exists() } ?: run { Log.i(TAG, "probe skipped: no files/dev-fcm.json"); return }
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try { probe(ep, file.readText()) } catch (e: Exception) { Log.e(TAG, "probe failed: ${e.javaClass.simpleName}: ${e.message}") } finally { pending.finish() }
        }
    }

    private suspend fun probe(ep: DebugProbeEntryPoint, json: String) {
        val firebase = ep.bootstrap()
        val root = Json.parseToJsonElement(json).jsonObject
        val f = (root["fcm"] ?: root).jsonObject
        fun s(k: String) = (f[k] as JsonPrimitive).content
        val opts = FcmOptions(s("projectId"), s("applicationId"), s("apiKey"), s("gcmSenderId"))
        firebase.ensure(opts)
        val t = firebase.token()
        Log.i(TAG, "FCM token obtained: ${t.take(8)}… hash=${t.hashCode()}")
        try { firebase.ensure(opts.copy(projectId = opts.projectId + "-x")); firebase.token() } catch (e: Exception) {
            Log.i(TAG, "switch: token on altered options failed as expected (${e.javaClass.simpleName})")
        }
        firebase.ensure(opts)
        val t2 = firebase.token(); Log.i(TAG, "switch: token after switching back hash=${t2.hashCode()} (before ${t.hashCode()})")
        selfTest(ep)
        firebase.release()          // leave nothing behind: an unpaired phone has no Firebase app
    }

    private fun selfTest(ep: DebugProbeEntryPoint) {
        val signer = ep.signer(); val store = ep.store()
        val pem = signer.generate()
        val sig = signer.sign("tok|abc".toByteArray())
        val der = java.util.Base64.getMimeDecoder().decode(pem.lines().filter { !it.startsWith("-----") }.joinToString(""))
        val pub = java.security.KeyFactory.getInstance("EC").generatePublic(java.security.spec.X509EncodedKeySpec(der))
        val ok = java.security.Signature.getInstance("SHA256withECDSA").run {
            initVerify(pub); update("tok|abc".toByteArray()); verify(java.util.Base64.getDecoder().decode(sig))
        }
        signer.delete()
        Log.i(TAG, "selfTest keystore: signature verifies=$ok pemBytes=${der.size} keyDeleted=${!signer.hasKey()}")
        val probe = Pairing("d", "a", "p", "https://x", "pem", null, "t")
        store.save(probe); val back = store.load(); store.clear()
        Log.i(TAG, "selfTest store: roundTrip=${back == probe} cleared=${store.load() == null}")
    }

    private companion object { const val TAG = "GwProbe" }
}
