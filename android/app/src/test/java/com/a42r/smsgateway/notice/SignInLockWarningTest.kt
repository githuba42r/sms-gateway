package com.a42r.smsgateway.notice

import com.a42r.smsgateway.auth.PhoneAuthSettings
import com.a42r.smsgateway.auth.ScreenLock
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.ui.SignInSettingsViewModel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Review M4 (accepted risk, Task 74b): the Sign-in approval page warns when the phone has no screen lock. No behaviour change. */
class SignInLockWarningTest {
    @Test fun warningFollowsTheInjectedScreenLockAndRefreshes() {
        var secure = false
        val settings = PhoneAuthSettings(MemoryKv())
        val vm = SignInSettingsViewModel(settings, ScreenLock { secure })
        assertFalse(vm.secure.value); assertTrue(vm.noLockWarning())
        secure = true; vm.refreshLock()                                     // the user set a lock and came back (ON_RESUME)
        assertTrue(vm.secure.value); assertFalse(vm.noLockWarning())
        secure = false; vm.refreshLock(); assertTrue(vm.noLockWarning())
    }

    @Test fun theWarningChangesNoSetting() {
        val settings = PhoneAuthSettings(MemoryKv())
        val vm = SignInSettingsViewModel(settings, ScreenLock { false })
        assertTrue(vm.noLockWarning())
        assertEquals(true to true, settings.approveEnabled to settings.requireFingerprint)
        vm.setFingerprint(false); assertFalse(settings.requireFingerprint)  // the existing toggle is unchanged (Apply when no lock)
    }
}
