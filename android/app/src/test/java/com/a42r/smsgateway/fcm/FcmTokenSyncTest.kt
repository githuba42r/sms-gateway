package com.a42r.smsgateway.fcm

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.TokenUpdateOutcome
import com.a42r.smsgateway.pairing.FakeGateway
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.sms.FakeApi
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FcmTokenSyncTest {
    private val fcm = FcmOptions("p", "a", "k", "s")
    private val gateway = FakeGateway().apply { token = "NEWTOKEN-0123456789012345" }
    private val store = FakeStore().apply { current = Pairing("d", "auth", "pk", "https://sms.example.com", "PEM", fcm, "OLDTOKEN-0123456789012345") }
    private val api = FakeApi()
    private val state = GatewayState(memKv()) { 0L }
    private val sync = FcmTokenSync(FirebaseBootstrap(gateway), store, api, state)

    @Test fun changedTokenIsPutAndStoredOnlyAfter2xx() = runTest {
        assertEquals(TokenSyncResult.Synced, sync.sync())
        assertEquals(listOf("NEWTOKEN-0123456789012345"), api.tokenCalls)
        assertEquals("NEWTOKEN-0123456789012345", store.current!!.fcmToken)
    }

    @Test fun unchangedTokenMakesNoCall() = runTest {
        gateway.token = "OLDTOKEN-0123456789012345"
        assertEquals(TokenSyncResult.Unchanged, sync.sync()); assertTrue(api.tokenCalls.isEmpty())
    }

    @Test fun idempotentSecondRunDoesNothing() = runTest {
        sync.sync(); assertEquals(TokenSyncResult.Unchanged, sync.sync()); assertEquals(1, api.tokenCalls.size)
    }

    @Test fun storedTokenUnchangedWhenServerFails() = runTest {
        api.tokenResult = TokenUpdateOutcome.RetryLater
        assertEquals(TokenSyncResult.RetryLater, sync.sync())
        assertEquals("OLDTOKEN-0123456789012345", store.current!!.fcmToken)
        api.tokenResult = TokenUpdateOutcome.Ok
        assertEquals(TokenSyncResult.Synced, sync.sync())     // next attempt retries
    }

    @Test fun pairingWithoutRecordedTokenPushesOnce() = runTest {
        store.current = store.current!!.copy(fcmToken = null)
        assertEquals(TokenSyncResult.Synced, sync.sync())
    }

    @Test fun unauthorizedSetsPairingInvalidFlag() = runTest {
        api.tokenThrow = PairingInvalidException()
        assertEquals(TokenSyncResult.PairingInvalid, sync.sync())
        assertTrue(state.pairingInvalid)
        assertEquals("OLDTOKEN-0123456789012345", store.current!!.fcmToken)
    }

    @Test fun tokenFetchFailureIsRetryLater() = runTest {
        gateway.tokenError = RuntimeException("SERVICE_NOT_AVAILABLE")
        assertEquals(TokenSyncResult.RetryLater, sync.sync()); assertTrue(api.tokenCalls.isEmpty())
    }

    @Test fun networkExceptionIsRetryLater() = runTest {
        api.tokenThrow = com.a42r.smsgateway.net.GatewayIoException("io")
        assertEquals(TokenSyncResult.RetryLater, sync.sync())
    }

    @Test fun definitiveRejectionIsNotRetried() = runTest {
        api.tokenResult = TokenUpdateOutcome.Rejected(422)
        assertEquals(TokenSyncResult.Rejected, sync.sync())
    }

    @Test fun notPairedDoesNothing() = runTest {
        store.current = null
        assertEquals(TokenSyncResult.NotPaired, sync.sync()); assertFalse(gateway.log.contains("token"))
    }

    @Test fun missingNamedAppIsRecreatedFromStoredOptions() = runTest {
        sync.sync(); assertEquals("p", gateway.options?.projectId)
    }

    @Test fun onNewTokenTriggersSyncToo() = runTest {
        assertEquals(TokenSyncResult.Synced, sync.onNewToken("ignored-the-sdk-token-is-reread"))
    }

    @Test fun storeWriteFailureAfter2xxNeverThrowsAndRetries() = runTest {
        val failing = object : com.a42r.smsgateway.data.PairingStore by store {
            override fun updateFcmToken(deviceId: String, token: String): Boolean = throw IllegalStateException("disk full")
        }
        val s = FcmTokenSync(FirebaseBootstrap(gateway), failing, api, state)
        assertEquals(TokenSyncResult.RetryLater, s.sync())
        assertEquals("OLDTOKEN-0123456789012345", store.current!!.fcmToken)
    }

    @Test fun tokenIsStoredThroughTheSingleKeyUpdateNotAFullSave() = runTest {
        var saves = 0; var updates = 0
        val counting = object : com.a42r.smsgateway.data.PairingStore by store {
            override fun save(pairing: Pairing) { saves++; store.save(pairing) }
            override fun updateFcmToken(deviceId: String, token: String): Boolean { updates++; return store.updateFcmToken(deviceId, token) }
        }
        assertEquals(TokenSyncResult.Synced, FcmTokenSync(FirebaseBootstrap(gateway), counting, api, state).sync())
        assertEquals(0, saves); assertEquals(1, updates)
    }

    @Test fun insecureServerIsNotRetried() = runTest {
        api.tokenThrow = com.a42r.smsgateway.net.InsecureServerException()
        assertEquals(TokenSyncResult.Insecure, sync.sync())
    }

    @Test fun aRejectedTokenIsNotPutAgainOnEveryRun() = runTest {
        api.tokenResult = TokenUpdateOutcome.Rejected(422)
        assertEquals(TokenSyncResult.Rejected, sync.sync())
        assertEquals(TokenSyncResult.Rejected, sync.sync()); assertEquals(TokenSyncResult.Rejected, sync.sync())
        assertEquals(1, api.tokenCalls.size)
        gateway.token = "ROTATED-0123456789012345678"            // a new token is tried again
        api.tokenResult = TokenUpdateOutcome.Ok
        assertEquals(TokenSyncResult.Synced, sync.sync()); assertEquals(2, api.tokenCalls.size)
    }

    /** Task 51 M9: the server removed the phone during the PUT: the wipe already ran, the result says so and nothing is flagged. */
    @Test fun deviceRemovedDuringThePutIsRemovedNotPairingInvalid() = runTest {
        api.tokenThrow = com.a42r.smsgateway.net.DeviceRemovedException()
        assertEquals(TokenSyncResult.Removed, sync.sync()); assertFalse(state.pairingInvalid)
    }
}
