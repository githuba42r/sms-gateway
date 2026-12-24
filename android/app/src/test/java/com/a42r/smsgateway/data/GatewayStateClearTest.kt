package com.a42r.smsgateway.data

import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 51 M10 + I1: what a wipe of the plain state keeps, and the plain paired-device id used while secure storage is unreadable. */
class GatewayStateClearTest {
    private val state = GatewayState(memKv()) { 7L }

    @Test fun clearKeepsPermissionAndStorageResetMemoryButForgetsThePairing() {
        state.markPermissionAsked("phone"); state.smsPermissionAsked = true
        state.noteStorageReset("limits"); state.noteStorageReset("pairing")
        state.count("x"); state.pairingInvalid = true; state.pairedDeviceId = "dev"; state.setupAutoShown = true
        state.clear()
        assertTrue(state.permissionAsked("phone")); assertTrue(state.smsPermissionAsked)
        assertEquals(7L, state.storageResetMs("limits")); assertEquals(7L, state.storageResetMs("pairing"))
        assertEquals(0, state.counter("x")); assertFalse(state.pairingInvalid); assertNull(state.pairedDeviceId); assertFalse(state.setupAutoShown)
    }

    private fun unavailable(inner: FakeStore = FakeStore()) = object : PairingStore by inner {
        override val available = false
        override fun load(): Pairing? = null
    }

    @Test fun pairedIdComesFromTheStoreWhenReadable() {
        val s = FakeStore().apply { current = Pairing("dev", "a", "k", "https://h", "p", null) }
        state.pairedDeviceId = "stale"
        assertEquals("dev", PairedDeviceId.resolve(s, state))
    }

    @Test fun readableButUnpairedStoreMeansUnpairedWhateverThePlainCopySays() {
        state.pairedDeviceId = "dev"
        assertNull(PairedDeviceId.resolve(FakeStore(), state))
    }

    @Test fun unreadableStoreFallsBackToThePlainCopy() {
        state.pairedDeviceId = "dev"
        assertEquals("dev", PairedDeviceId.resolve(unavailable(), state))
        state.pairedDeviceId = null
        assertNull(PairedDeviceId.resolve(unavailable(), state))
    }

    @Test fun mirrorFollowsTheStoreOnlyWhileItIsReadable() {
        val s = FakeStore().apply { current = Pairing("dev", "a", "k", "https://h", "p", null) }
        PairedDeviceId.mirror(s, state); assertEquals("dev", state.pairedDeviceId)       // an install paired before Task 51
        PairedDeviceId.mirror(unavailable(), state); assertEquals("dev", state.pairedDeviceId)
        PairedDeviceId.mirror(FakeStore(), state); assertNull(state.pairedDeviceId)
    }
}
