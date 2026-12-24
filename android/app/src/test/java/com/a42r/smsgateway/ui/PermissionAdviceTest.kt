package com.a42r.smsgateway.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PermissionAdviceTest {
    @Test fun grantedNeedsNothing() { val a = PermissionAdvice.of(granted = true, askedBefore = true, canAskAgain = false, sdk = 35); assertEquals(PermissionAdvice.State.Granted, a.state); assertFalse(a.offerAppInfo) }
    @Test fun neverAskedYetAsksNormally() { val a = PermissionAdvice.of(false, askedBefore = false, canAskAgain = false, sdk = 35); assertEquals(PermissionAdvice.State.CanAsk, a.state); assertFalse(a.offerAppInfo) }
    @Test fun deniedOnceCanAskAgain() { val a = PermissionAdvice.of(false, true, canAskAgain = true, sdk = 35); assertEquals(PermissionAdvice.State.CanAsk, a.state) }
    @Test fun permanentDenialOffersTheAppInfoDeepLink() { val a = PermissionAdvice.of(false, true, canAskAgain = false, sdk = 35); assertEquals(PermissionAdvice.State.PermanentlyDenied, a.state); assertTrue(a.offerAppInfo) }
    @Test fun restrictedSettingsHintFromAndroid13() {
        assertTrue(PermissionAdvice.of(false, true, false, sdk = 33).restrictedSettingsHint)
        assertFalse(PermissionAdvice.of(false, true, false, sdk = 32).restrictedSettingsHint)
        assertTrue(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("Allow restricted settings"))
        assertTrue(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("App info"))
    }
    @Test fun restrictedHintAlsoWhenNeverAsked() = assertTrue(PermissionAdvice.of(false, false, false, sdk = 35).restrictedSettingsHint)
}
