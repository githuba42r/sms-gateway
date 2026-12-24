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
            return PermissionAdvice(if (permanent) State.PermanentlyDenied else State.CanAsk, permanent, sdk >= 33)
        }

        const val RESTRICTED_SETTINGS_TEXT =
            "Android 13 and newer block SMS permission for apps installed outside the Play Store until you allow it: open App info for " +
                "SMS Gateway, tap the three-dot menu (top right) and choose \"Allow restricted settings\" (Android 15 asks for your screen lock), " +
                "then come back and tap Allow sending SMS. If the menu item is missing, the block is not active."
    }
}
