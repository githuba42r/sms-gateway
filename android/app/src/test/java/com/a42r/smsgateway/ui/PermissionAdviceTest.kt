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
    @Test fun restrictedSettingsHintOnlyAfterADenialOnAndroid13Plus() {
        assertTrue(PermissionAdvice.of(false, true, false, sdk = 33).restrictedSettingsHint)
        assertTrue(PermissionAdvice.of(false, true, true, sdk = 35).restrictedSettingsHint)
        assertFalse(PermissionAdvice.of(false, true, false, sdk = 32).restrictedSettingsHint)
        assertTrue(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("Allow restricted settings"))
        assertTrue(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("App info"))
    }
    @Test fun noRestrictedHintBeforeTheFirstAsk() = assertFalse(PermissionAdvice.of(false, false, false, sdk = 35).restrictedSettingsHint)
    @Test fun restrictedTextDoesNotClaimTheBlockAlwaysApplies() {
        assertTrue(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("may"))
        assertFalse(PermissionAdvice.RESTRICTED_SETTINGS_TEXT.contains("13 and newer block"))
    }
}
