package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.memKv
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ContactsSyncStoreTest {
    private val kv = memKv()
    private val store = ContactsSyncStore(kv)

    @Test fun keepsLastRunAndLastSuccessSeparately() {
        assertNull(store.lastResult()); assertNull(store.lastOk())
        store.record(ContactsSyncResult(10, 1234, true, false, null))
        store.record(ContactsSyncResult(20, 0, false, false, "http_422"))
        assertEquals("http_422", store.lastResult()!!.error); assertEquals(ContactsSyncResult(10, 1234, true, false, null), store.lastOk())
    }

    @Test fun clearForgetsEverythingItWrote() {
        store.record(ContactsSyncResult(10, 5, true, true, null)); store.addTrigger(7, 8); store.trailingAtMs = 9; store.permissionWas = true
        store.clear()
        assertNull(store.lastResult()); assertNull(store.lastOk()); assertEquals(emptyList<Long>(), store.triggerTimes()); assertNull(store.trailingAtMs); assertNull(store.permissionWas)
        assertEquals(emptySet<String>(), kv.keys())
    }

    @Test fun onlyCountsAndTimesAreStored() {
        store.record(ContactsSyncResult(10, 5, true, true, null))
        assertTrue(kv.keys().all { it.startsWith("ct_") }); assertTrue(kv.keys().all { k -> kv.get(k)!!.length < 40 })
    }
}
