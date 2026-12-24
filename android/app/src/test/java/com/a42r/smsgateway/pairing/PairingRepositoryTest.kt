package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingRepositoryTest {
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val payload = PairingPayload(1, "https://sms.example.com", "SERVERPEM", "tok123", 2000, fcm)
    private val api = FakeApi()
    private val signer = FakeSigner()
    private val gateway = FakeGateway()
    private val store = FakeStore()
    private val sims = FakeSims(listOf(SimInfo(3, "+61400111222", "Telstra")))
    private fun repo(now: Long = 1000) = PairingRepository(
        api, signer, FirebaseBootstrap(gateway), store, sims, deviceName = "Samsung S25", model = "SM-S931B", nowSeconds = { now })

    @Test fun registersWithSignatureOverFcmTokenPipeToken() = runTest {
        val r = repo().pair(payload)
        assertTrue(r.isSuccess)
        val (url, req) = api.requests.single()
        assertEquals("https://sms.example.com", url)
        assertEquals("tok123", req.token); assertNull(req.code)
        assertEquals("FCMTOKEN", req.fcmToken)
        assertEquals("PUBPEM", req.devicePubkey)
        assertEquals(listOf("FCMTOKEN|tok123"), signer.signed)
        assertEquals("SIG(FCMTOKEN|tok123)", req.signature)
        assertEquals("Samsung S25", req.name); assertEquals("SM-S931B", req.model)
        assertEquals(listOf(SimInfo(3, "+61400111222", "Telstra")), req.sims)
    }

    @Test fun codeProofIsSignedAndSentAsCode() = runTest {
        repo().pair(payload, code = "ABCD2345")
        val req = api.requests.single().second
        assertEquals("ABCD2345", req.code); assertNull(req.token)
        assertEquals(listOf("FCMTOKEN|ABCD2345"), signer.signed)
    }

    @Test fun persistsRegistration() = runTest {
        val p = repo().pair(payload).getOrThrow()
        assertEquals(Pairing("dev1", "smsgwd_x", "cHVzaA==", "https://sms.example.com", "SERVERPEM", fcm), p)
        assertEquals(p, store.current)
        assertEquals("proj-a", gateway.options?.projectId)
    }

    @Test fun missingFcmBlockFailsWithoutNetwork() = runTest {
        val r = repo().pair(payload.copy(fcm = null))
        assertEquals(PairingError.NoFcmOptions, (r.exceptionOrNull() as PairingFailure).error)
        assertTrue(api.requests.isEmpty())
    }

    @Test fun expiredPayloadFailsBeforeWipingExistingPairing() = runTest {
        store.current = Pairing("old", "a", "b", "https://x", "pem", fcm)
        val r = repo(now = 5000).pair(payload)
        assertEquals(PairingError.Expired, (r.exceptionOrNull() as PairingFailure).error)
        assertEquals("old", store.current?.deviceId)
    }

    @Test fun rePairWipesOldStateAndToken() = runTest {
        store.current = Pairing("old", "a", "b", "https://x", "pem", fcm)
        gateway.options = fcm
        val r = repo().pair(payload.copy(fcm = FcmOptions("proj-b", "1:2:android:b", "kb", "2")))
        assertTrue(r.isSuccess)
        assertEquals("dev1", store.current?.deviceId)
        // old token + app removed before the new app comes up; key regenerated
        assertEquals(listOf("deleteToken", "deleteApp", "init:proj-b", "token"), gateway.log)
        assertEquals(listOf("delete", "generate"), signer.log)
    }

    @Test fun failedRegistrationLeavesNothingPersisted() = runTest {
        api.response = Result.failure(PairingFailure(PairingError.CodeUsedOrExpired, "410"))
        val r = repo().pair(payload)
        assertEquals(PairingError.CodeUsedOrExpired, (r.exceptionOrNull() as PairingFailure).error)
        assertNull(store.current)
        assertFalse(signer.exists)
        assertEquals("deleteApp", gateway.log.last())
    }

    @Test fun fcmTokenFailureMapsToFcmFailed() = runTest {
        gateway.tokenError = RuntimeException("SERVICE_NOT_AVAILABLE")
        val r = repo().pair(payload)
        assertEquals(PairingError.FcmFailed, (r.exceptionOrNull() as PairingFailure).error)
        assertTrue(api.requests.isEmpty())
        assertNull(store.current)
    }

    @Test fun unpairWipesEverything() = runTest {
        val repo = repo(); repo.pair(payload)
        repo.unpair()
        assertNull(store.current); assertFalse(signer.exists)
        assertEquals(listOf("deleteToken", "deleteApp"), gateway.log.takeLast(2))
    }
}
