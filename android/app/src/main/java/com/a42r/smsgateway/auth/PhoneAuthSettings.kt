package com.a42r.smsgateway.auth

import com.a42r.smsgateway.data.KeyValueStore

/**
 * The phone's own sign-in switches (Settings, "Sign-in approval"), in their own prefs file:
 *  - [approveEnabled] "Approve sign-ins on this phone": ON by default (D21 and the §13 Q1 default). While on, the heartbeat `caps`
 *    carry `phone_auth`; a change sends a heartbeat at once ([onChange]).
 *  - [requireFingerprint] "Require fingerprint to approve sign-ins": ON by default (D15). Turning it OFF needs one unlock when the
 *    phone has a screen lock ([FingerprintSettingPolicy]); the UI enforces that before calling the setter.
 * They belong to the phone, not to a pairing: an unpair does not reset them.
 */
class PhoneAuthSettings(private val kv: KeyValueStore, private val onChange: () -> Unit = {}) {
    var approveEnabled: Boolean
        get() = kv.get(APPROVE) != "0"
        set(v) { val before = approveEnabled; kv.put(APPROVE, if (v) "1" else "0"); if (before != v) onChange() }

    var requireFingerprint: Boolean
        get() = kv.get(FINGERPRINT) != "0"
        set(v) { kv.put(FINGERPRINT, if (v) "1" else "0") }

    private companion object { const val APPROVE = "approve_signins"; const val FINGERPRINT = "require_fingerprint" }
}

/** The heartbeat capability (D3, D21): only while "Approve sign-ins on this phone" is on. */
object PhoneAuthCaps {
    const val PHONE_AUTH = "phone_auth"
    fun compute(approveEnabled: Boolean): List<String> = if (approveEnabled) listOf(PHONE_AUTH) else emptyList()
}

/** What a tap on a number does before the decision is sent (D15, §5.1 "Fingerprint"). */
enum class BiometricGate {
    /** Setting on and the phone has a screen lock: BiometricPrompt (fingerprint/face or the screen lock), then send with uv=true. */
    Prompt,
    /** Setting off: send at once with uv=false. */
    SendWithoutPrompt,
    /** Setting on but no screen lock: "This phone has no screen lock..."; nothing is approved. */
    NoScreenLock;

    companion object {
        /** Deny never goes through here: it never asks and always sends uv=false. */
        fun decide(requireFingerprint: Boolean, deviceSecure: Boolean): BiometricGate = when {
            !requireFingerprint -> SendWithoutPrompt
            deviceSecure -> Prompt
            else -> NoScreenLock
        }
    }
}

/** Turning "Require fingerprint" off asks for the fingerprint/screen lock once, if one exists, so a passer-by cannot lower it silently. */
enum class FingerprintSettingPolicy {
    Apply, VerifyFirst;

    companion object {
        fun onToggle(newValue: Boolean, deviceSecure: Boolean): FingerprintSettingPolicy =
            if (!newValue && deviceSecure) VerifyFirst else Apply
    }
}
