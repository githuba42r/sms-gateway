package com.a42r.smsgateway.ui

import com.a42r.smsgateway.ui.ChecklistRow.Id
import com.a42r.smsgateway.ui.ChecklistRow.State
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ChecklistTest {
    private fun perm(granted: Boolean, asked: Boolean = false, canAsk: Boolean = true) = PermissionSnapshot(granted, asked, canAsk)
    private val allGood = ChecklistInputs(sdk = 35, sendSms = perm(true), phone = perm(true), notifications = perm(true), batteryUnrestricted = true, contacts = perm(true),
        receiveSms = perm(true), readSms = perm(true), writeContacts = perm(true), receiveMms = perm(true))
    private fun rows(i: ChecklistInputs) = Checklist.build(i).rows.associate { it.id to it.state }

    @Test fun everythingGrantedIsAllSet() {
        val c = Checklist.build(allGood)
        assertTrue(c.allSet); assertTrue(c.rows.filter { it.id != Id.RestrictedSettings }.all { it.state == State.Ok })
    }

    @Test fun neverAskedPermissionOffersTheDialog() {
        val r = rows(allGood.copy(sendSms = perm(false)))
        assertEquals(State.NeedsAction, r[Id.SendSms]); assertEquals(State.Ok, r[Id.PhoneInfo])
        assertFalse(Checklist.build(allGood.copy(sendSms = perm(false))).allSet)
    }

    @Test fun deniedWithoutRationaleAfterAskingIsPermanentAndPointsToAppInfo() {
        val r = rows(allGood.copy(phone = perm(false, asked = true, canAsk = false)))
        assertEquals(State.PermanentlyDenied, r[Id.PhoneInfo])
    }

    @Test fun deniedOnceButStillAskableIsNeedsAction() {
        assertEquals(State.NeedsAction, rows(allGood.copy(notifications = perm(false, asked = true, canAsk = true)))[Id.Notifications])
    }

    @Test fun notificationsNotApplicableBelowAndroid13AndDoNotBlockAllSet() {
        val i = allGood.copy(sdk = 31, notifications = perm(false))
        assertEquals(State.NotApplicable, rows(i)[Id.Notifications]); assertTrue(Checklist.build(i).allSet)
    }

    @Test fun batteryRowIsUnrestrictedOrNeedsAction() {
        assertEquals(State.NeedsAction, rows(allGood.copy(batteryUnrestricted = false))[Id.Battery])
        assertFalse(Checklist.build(allGood.copy(batteryUnrestricted = false)).allSet)
    }

    @Test fun restrictedSettingsGuidanceOnlyOnAndroid13Plus() {
        assertEquals(State.Guidance, rows(allGood)[Id.RestrictedSettings])
        assertEquals(null, rows(allGood.copy(sdk = 31))[Id.RestrictedSettings])
    }

    @Test fun guidanceNeverCountsAgainstAllSetButIsHighlightedWhenAPermissionIsBlocked() {
        assertTrue(Checklist.build(allGood).allSet)
        assertTrue(Checklist.build(allGood.copy(sendSms = perm(false, true, false))).highlightRestricted)
        assertFalse(Checklist.build(allGood).highlightRestricted)
    }

    @Test fun rowsAreInTheDocumentedOrderAndExtensible() {
        assertEquals(listOf(Id.SendSms, Id.ReceiveSms, Id.PhoneInfo, Id.Notifications, Id.Battery, Id.Contacts, Id.WriteContacts, Id.ReadSms, Id.ReceiveMms, Id.RestrictedSettings),
            Checklist.build(allGood).rows.map { it.id })
        val extra = Checklist.build(allGood.copy(sdk = 31), extraRows = listOf(ChecklistRow(Id.Battery, State.NeedsAction)))
        assertFalse(extra.allSet); assertEquals(State.NeedsAction, extra.rows.last().state)
    }

    // ---- Task 42: contacts row (optional: never blocks "all set", never nags) ----
    @Test fun contactsRowStatesFollowThePermission() {
        fun st(c: PermissionSnapshot) = rows(allGood.copy(contacts = c))[Id.Contacts]
        assertEquals(State.Ok, st(perm(true)))
        assertEquals(State.Optional, st(perm(false)))                                   // never asked: offered, not demanded
        assertEquals(State.NotAllowed, st(perm(false, asked = true, canAsk = true)))      // denied once: "Not allowed", can ask again
        assertEquals(State.PermanentlyDenied, st(perm(false, asked = true, canAsk = false)))   // App-info deep link
    }

    @Test fun contactsNeverAffectsAllSetOrTheRestrictedHint() {
        for (c in listOf(perm(false), perm(false, true, true), perm(false, true, false))) {
            val cl = Checklist.build(allGood.copy(contacts = c)); assertTrue(cl.allSet); assertFalse(cl.highlightRestricted)
        }
    }

    @Test fun contactsRowIsListedBeforeTheRestrictedGuidance() {
        val ids = Checklist.build(allGood).rows.map { it.id }
        assertTrue(ids.indexOf(Id.Contacts) in (ids.indexOf(Id.Battery) + 1) until ids.indexOf(Id.RestrictedSettings))
    }

    // ---- Task 17: receive SMS (required for inbound) and read SMS (optional, history only) ----
    @Test fun receiveSmsRowIsARequiredPermissionRow() {
        fun st(c: PermissionSnapshot) = rows(allGood.copy(receiveSms = c))[Id.ReceiveSms]
        assertEquals(State.Ok, st(perm(true)))
        assertEquals(State.NeedsAction, st(perm(false)))
        assertEquals(State.NeedsAction, st(perm(false, asked = true, canAsk = true)))
        assertEquals(State.PermanentlyDenied, st(perm(false, asked = true, canAsk = false)))
        assertFalse(Checklist.build(allGood.copy(receiveSms = perm(false))).allSet)
    }

    @Test fun aBlockedReceiveSmsHighlightsTheRestrictedSettingsGuidance() {
        assertTrue(Checklist.build(allGood.copy(receiveSms = perm(false, true, false))).highlightRestricted)
        assertFalse(Checklist.build(allGood.copy(receiveSms = perm(false, true, true))).highlightRestricted)
    }

    @Test fun readSmsIsOptionalLikeContactsButItsBlockIsARestrictedSetting() {
        fun st(c: PermissionSnapshot) = rows(allGood.copy(readSms = c))[Id.ReadSms]
        assertEquals(State.Ok, st(perm(true)))
        assertEquals(State.Optional, st(perm(false)))
        assertEquals(State.NotAllowed, st(perm(false, asked = true, canAsk = true)))
        assertEquals(State.PermanentlyDenied, st(perm(false, asked = true, canAsk = false)))
        for (c in listOf(perm(false), perm(false, true, true), perm(false, true, false))) assertTrue(Checklist.build(allGood.copy(readSms = c)).allSet)
        assertTrue(Checklist.build(allGood.copy(readSms = perm(false, true, false))).highlightRestricted)
    }

    @Test fun smsRowsDefaultToNotGrantedSoOlderCallersAreNotToldAllIsSet() {
        val i = ChecklistInputs(sdk = 35, sendSms = perm(true), phone = perm(true), notifications = perm(true), batteryUnrestricted = true)
        assertEquals(State.NeedsAction, rows(i)[Id.ReceiveSms]); assertFalse(Checklist.build(i).allSet)
    }

    // ---- Task 59: contact editing row (optional like Contacts) ----
    @Test fun writeContactsRowIsOptionalNeverBlocksAllSetAndIsNotNagged() {
        fun st(c: PermissionSnapshot) = rows(allGood.copy(writeContacts = c))[Id.WriteContacts]
        assertEquals(State.Optional, st(perm(false, false, true))); assertEquals(State.NotAllowed, st(perm(false, true, true)))
        assertEquals(State.PermanentlyDenied, st(perm(false, true, false))); assertEquals(State.Ok, st(perm(true)))
        for (c in listOf(perm(false, false, true), perm(false, true, true), perm(false, true, false), perm(true))) {
            val cl = Checklist.build(allGood.copy(writeContacts = c)); assertTrue(cl.allSet); assertFalse(cl.highlightRestricted)
        }
        assertTrue(Id.WriteContacts in Checklist.OPTIONAL)
    }

    // ---- MMS: RECEIVE_MMS is only the early wake-up, so it is optional and never blocks "all set" ----
    @Test fun receiveMmsIsOptionalAndNeverBlocksAllSet() {
        fun st(c: PermissionSnapshot) = rows(allGood.copy(receiveMms = c))[Id.ReceiveMms]
        assertEquals(State.Ok, st(perm(true)))
        assertEquals(State.Optional, st(perm(false)))
        assertEquals(State.NotAllowed, st(perm(false, asked = true, canAsk = true)))
        assertEquals(State.PermanentlyDenied, st(perm(false, asked = true, canAsk = false)))
        for (c in listOf(perm(false), perm(false, true, true), perm(false, true, false))) assertTrue(Checklist.build(allGood.copy(receiveMms = c)).allSet)
        assertTrue(Checklist.build(allGood.copy(receiveMms = perm(false, true, false))).highlightRestricted)
    }
}
