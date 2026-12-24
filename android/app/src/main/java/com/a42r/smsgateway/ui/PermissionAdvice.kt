package com.a42r.smsgateway.ui

/** Pure decision logic for the SEND_SMS permission UI (so it is JVM-testable). */
data class PermissionAdvice(val state: State, val offerAppInfo: Boolean, val restrictedSettingsHint: Boolean) {
    enum class State { Granted, CanAsk, PermanentlyDenied }

    companion object {
        /**
         * [askedBefore]: the system dialog was shown at least once. [canAskAgain]: `shouldShowRequestPermissionRationale`. Asked before and
         * no rationale means "don't ask again" (or a restricted-settings block): only the App-info page can fix it.
         */
        fun of(granted: Boolean, askedBefore: Boolean, canAskAgain: Boolean, sdk: Int): PermissionAdvice {
            if (granted) return PermissionAdvice(State.Granted, false, false)
            val permanent = askedBefore && !canAskAgain
            // Only after a denial: an app installed from a store (or by adb) is usually not restricted at all, so the hint would mislead.
            return PermissionAdvice(if (permanent) State.PermanentlyDenied else State.CanAsk, permanent, sdk >= 33 && askedBefore)
        }

        const val RESTRICTED_SETTINGS_TEXT =
            "If Android refused the SMS permission without asking, it may be blocking it because the app was installed from a file " +
                "(Android 13 and newer may do this; Android 15 is stricter). Open App info for SMS Gateway, tap the three-dot menu (top right) " +
                "and choose \"Allow restricted settings\" (you may be asked for your screen lock), then come back and tap Allow sending SMS. " +
                "If that menu item is missing, nothing is blocked."
    }
}
