package com.a42r.smsgateway.auth

import com.a42r.smsgateway.ui.Checklist
import com.a42r.smsgateway.ui.ChecklistInputs
import com.a42r.smsgateway.ui.ChecklistRow
import com.a42r.smsgateway.ui.PermissionSnapshot
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The notification and checklist texts that the spec fixes (lock screen "Sign-in request"; the Notifications rationale). */
class SignInStringsTest {
    private val xml = (File("src/main/res/values/strings.xml").takeIf { it.exists() } ?: File("app/src/main/res/values/strings.xml")).readText()
    private fun str(name: String) = Regex("<string name=\"$name\">(.*?)</string>").find(xml)!!.groupValues[1]

    @Test fun lockScreenAndTitleSayOnlySignInRequest() {
        assertEquals("Sign-in request", str("signin_notif_title"))
        assertEquals("Tap to review a sign-in to %1\$s", str("signin_notif_text"))
        assertEquals("Deny", str("signin_deny"))
    }

    @Test fun numberDescriptionIsTheSamePatternForEveryButton() { assertEquals("Number %1\$d", str("signin_number_cd")) }

    @Test fun notificationsRationaleMentionsSignInRequestsAndTheAppOpenFallback() {
        val why = str("step_notif_why")
        assertTrue(why.contains("sign-in requests")); assertTrue(why.contains("when you open the app"))
    }

    /** No new checklist row: Notifications is the one row (required on 13+, as before), with its updated rationale. */
    @Test fun noNewChecklistRow() {
        val ok = PermissionSnapshot(true, true, false)
        val rows = Checklist.build(ChecklistInputs(33, ok, ok, PermissionSnapshot(false, true, false), true)).rows
        assertEquals(1, rows.count { it.id == ChecklistRow.Id.Notifications })
        assertEquals(ChecklistRow.State.PermanentlyDenied, rows.single { it.id == ChecklistRow.Id.Notifications }.state)
        assertFalse(ChecklistRow.Id.values().any { it.name.contains("SignIn", ignoreCase = true) })
    }
}
