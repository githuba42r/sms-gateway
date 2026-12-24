package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.ui.ContactsStatus
import org.junit.Assert.assertEquals
import org.junit.Test

class ContactsStatusTest {
    private val ok = ContactsSyncResult(100, 1234, true, false, null)
    private fun st(granted: Boolean, asked: Boolean, last: ContactsSyncResult?, lastOk: ContactsSyncResult? = last?.takeIf { it.ok }) = ContactsStatus.of(granted, asked, last, lastOk)

    @Test fun neverAskedIsOff() = assertEquals(ContactsStatus.Off, st(false, false, null))
    @Test fun deniedOrRevokedIsNotAllowedEvenWithAnOldSuccess() {
        assertEquals(ContactsStatus.NotAllowed, st(false, true, null)); assertEquals(ContactsStatus.NotAllowed, st(false, true, ok))
    }
    @Test fun grantedWithoutAResultWaits() = assertEquals(ContactsStatus.Waiting, st(true, true, null))
    @Test fun syncedShowsCountAndTime() = assertEquals(ContactsStatus.Synced(1234, 100, false), st(true, true, ok))
    @Test fun truncatedIsReported() = assertEquals(ContactsStatus.Synced(20_000, 100, true), st(true, true, ContactsSyncResult(100, 20_000, true, true, null)))
    @Test fun failureShowsTheErrorAndTime() = assertEquals(ContactsStatus.Failed("http_422", 200), st(true, true, ContactsSyncResult(200, 0, false, false, "http_422"), ok))
}
