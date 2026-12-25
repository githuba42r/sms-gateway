package com.a42r.smsgateway.ui

import com.a42r.smsgateway.contacts.ContactsApplyStatus
import org.junit.Assert.assertEquals
import org.junit.Test

class ContactEditsStatusTest {
    @Test fun statusFollowsPermissionsThenTheLastRuns() {
        assertEquals(ContactEditsStatus.Off, ContactEditsStatus.of(false, true, ContactsApplyStatus(3, 1, 1, null)))
        assertEquals(ContactEditsStatus.NeedsRead, ContactEditsStatus.of(true, false, null))
        assertEquals(ContactEditsStatus.Waiting, ContactEditsStatus.of(true, true, null))
        assertEquals(ContactEditsStatus.Waiting, ContactEditsStatus.of(true, true, ContactsApplyStatus(0, null, 9, null)))
        assertEquals(ContactEditsStatus.Applied(3, 5), ContactEditsStatus.of(true, true, ContactsApplyStatus(3, 5, 9, null)))
        assertEquals(ContactEditsStatus.Failed("network", 9), ContactEditsStatus.of(true, true, ContactsApplyStatus(3, 5, 9, "network")))
    }
}
