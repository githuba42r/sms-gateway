package com.a42r.smsgateway.auth

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.content.ContextWrapper
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext

/** True when the phone has a screen lock (PIN, pattern, password; biometrics need one). Without one, BiometricPrompt cannot run. */
fun deviceSecure(c: Context): Boolean = c.getSystemService(KeyguardManager::class.java)?.isDeviceSecure == true

/** The screen-lock check as an injectable seam (JVM tests use a fake); [AndroidScreenLock] asks KeyguardManager. */
fun interface ScreenLock { fun secure(): Boolean }

class AndroidScreenLock(private val c: Context) : ScreenLock { override fun secure() = deviceSecure(c) }

/**
 * "Confirm it is you" for D15 and for turning the fingerprint setting off.
 *
 * The platform `android.hardware.biometrics.BiometricPrompt` is used (androidx.biometric is not a dependency of this build):
 *  - API 30+: `BIOMETRIC_STRONG or DEVICE_CREDENTIAL` (fingerprint/face, or the screen lock);
 *  - API 29: biometrics with the device-credential fallback (`setDeviceCredentialAllowed`);
 *  - API 26-28: the screen-lock confirmation (`KeyguardManager.createConfirmDeviceCredentialIntent`), which offers the fingerprint
 *    where the lock screen does.
 * Returns a function that starts the prompt; [onResult] gets true on success, false on cancel or error (nothing is sent then).
 */
@Composable
fun rememberUserVerification(title: String, subtitle: String, onResult: (Boolean) -> Unit): () -> Unit {
    val context = LocalContext.current
    val callback by rememberUpdatedState(onResult)
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { callback(it.resultCode == Activity.RESULT_OK) }
    return remember(context, title, subtitle) {
        {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                try { biometricPrompt(context, title, subtitle) { ok -> callback(ok) } } catch (e: Exception) { callback(false) }
            } else {
                @Suppress("DEPRECATION")
                val i = context.getSystemService(KeyguardManager::class.java)?.createConfirmDeviceCredentialIntent(title, subtitle)
                if (i == null) callback(false) else try { launcher.launch(i) } catch (e: Exception) { callback(false) }
            }
        }
    }
}

@androidx.annotation.RequiresApi(Build.VERSION_CODES.Q)
private fun biometricPrompt(context: Context, title: String, subtitle: String, done: (Boolean) -> Unit) {
    val b = BiometricPrompt.Builder(context).setTitle(title).setSubtitle(subtitle)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
    } else {
        @Suppress("DEPRECATION") b.setDeviceCredentialAllowed(true)
    }
    var answered = false
    fun once(ok: Boolean) { if (!answered) { answered = true; done(ok) } }
    b.build().authenticate(CancellationSignal(), context.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
        override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult?) = once(true)
        override fun onAuthenticationError(errorCode: Int, errString: CharSequence?) = once(false)
        // onAuthenticationFailed: one unrecognised finger; the prompt stays open.
    })
}

internal fun Context.findActivity(): Activity? {
    var c: Context? = this
    while (c is ContextWrapper) { if (c is Activity) return c; c = c.baseContext }
    return null
}
