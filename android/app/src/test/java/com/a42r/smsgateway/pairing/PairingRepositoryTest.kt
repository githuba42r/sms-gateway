package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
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
        assertEquals(Pairing("dev1", "smsgwd_x", "cHVzaA==", "https://sms.example.com", "SERVERPEM", fcm, fcmToken = "FCMTOKEN"), p)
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

    @Test fun missingFcmBlockFallsBackToBuildDefault() = runTest {
        val d = FcmOptions("default-proj", "1:9:android:d", "kd", "9")
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 }, defaultFcm = d).pair(payload.copy(fcm = null))
        assertTrue(r.isSuccess); assertEquals(d, store.current?.fcm); assertEquals("default-proj", gateway.options?.projectId)
    }

    @Test fun payloadFcmOverridesBuildDefault() = runTest {
        val d = FcmOptions("default-proj", "1:9:android:d", "kd", "9")
        PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 }, defaultFcm = d).pair(payload)
        assertEquals("proj-a", store.current?.fcm?.projectId)
    }

    @Test fun noPlayServicesFailsBeforeAnyWipe() = runTest {
        store.current = Pairing("old", "a", "b", "https://x", "pem", fcm)
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 }, playServices = { false }).pair(payload)
        assertEquals(PairingError.NoPlayServices, (r.exceptionOrNull() as PairingFailure).error)
        assertEquals("old", store.current?.deviceId); assertTrue(signer.log.isEmpty())
    }

    @Test fun rateLimitedKeepsRetryAfter() = runTest {
        api.response = Result.failure(PairingFailure(PairingError.RateLimited, "429", retryAfterS = 30))
        val f = repo().pair(payload).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.RateLimited, f.error); assertEquals(30, f.retryAfterS)
    }

    @Test fun codeFlowWithoutTokenWorks() = runTest {
        val r = repo().pair(payload.copy(token = null, expires = null), code = "ABCD2345")
        assertTrue(r.isSuccess)
        assertEquals("ABCD2345", api.requests.single().second.code)
    }

    @Test fun payloadWithoutTokenAndWithoutCodeIsInvalid() = runTest {
        val f = repo().pair(payload.copy(token = null, expires = null)).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.InvalidPayload, f.error)
    }

    @Test fun saveFailureIsRetriedOnceThenNamesTheOrphanDevice() = runTest {
        val flaky = object : com.a42r.smsgateway.data.PairingStore by store {
            var fails = 2
            override fun save(pairing: Pairing) { if (fails-- > 0) throw IllegalStateException("disk") else store.save(pairing) }
        }
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), flaky, sims, "n", "m", nowSeconds = { 1000 }).pair(payload)
        val f = r.exceptionOrNull() as PairingFailure
        assertEquals(PairingError.SaveFailed, f.error)
        assertTrue(f.message!!.contains("dev1")); assertTrue(f.message!!.contains("web UI"))
    }

    @Test fun saveFailureOnceIsRecoveredByRetry() = runTest {
        val flaky = object : com.a42r.smsgateway.data.PairingStore by store {
            var fails = 1
            override fun save(pairing: Pairing) { if (fails-- > 0) throw IllegalStateException("disk") else store.save(pairing) }
        }
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), flaky, sims, "n", "m", nowSeconds = { 1000 }).pair(payload)
        assertTrue(r.isSuccess); assertEquals("dev1", store.current?.deviceId)
    }

    @Test fun softwareEcSignatureOverFcmTokenPipeProofVerifiesAgainstExportedSpkiPem() = runTest {
        val sw = com.a42r.smsgateway.JcaTestSigner()
        PairingRepository(api, sw, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 }).pair(payload)
        val req = api.requests.single().second
        val der = java.util.Base64.getMimeDecoder().decode(req.devicePubkey.lines().filter { !it.startsWith("-----") }.joinToString(""))
        val pub = java.security.KeyFactory.getInstance("EC").generatePublic(java.security.spec.X509EncodedKeySpec(der))
        val ok = java.security.Signature.getInstance("SHA256withECDSA").run {
            initVerify(pub); update("FCMTOKEN|tok123".toByteArray()); verify(java.util.Base64.getDecoder().decode(req.signature))
        }
        assertTrue(ok)
        assertTrue(req.devicePubkey.startsWith("-----BEGIN PUBLIC KEY-----\n"))
    }

    // ---- wipe also forgets queued work and pending reports (every path: unpair, re-pair, failed pair) ----
    private val ledger = com.a42r.smsgateway.data.JobLedger(com.a42r.smsgateway.memKv())
    private var cancels = 0
    private fun wiringRepo() = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 },
        ledger = ledger, cancelWork = { cancels++ })

    @Test fun unpairClearsLedgerAndCancelsWork() = runTest {
        val r = wiringRepo(); r.pair(payload); ledger.fail("j1", "x"); cancels = 0
        r.unpair()
        assertEquals(0, ledger.size()); assertEquals(1, cancels)
    }

    @Test fun rePairToAnotherServerFlushesNothingOfTheOldOne() = runTest {
        store.current = Pairing("old", "a", "b", "https://old.example.com", "pem", fcm)
        ledger.fail("old-job", "x")
        assertTrue(wiringRepo().pair(payload).isSuccess)
        assertTrue(ledger.pendingReports().isEmpty()); assertTrue(cancels >= 1)
    }

    @Test fun failedPairAlsoClearsTheLedger() = runTest {
        api.response = Result.failure(PairingFailure(PairingError.CodeUsedOrExpired, "410"))
        ledger.fail("j", "x")
        wiringRepo().pair(payload)
        assertEquals(0, ledger.size())
    }

    @Test fun unavailableStorageRefusesToPairAndWipesNothing() = runTest {
        store.current = Pairing("old", "a", "b", "https://x", "pem", fcm)
        val down = object : com.a42r.smsgateway.data.PairingStore by store { override val available = false }
        ledger.fail("j", "x")
        val f = PairingRepository(api, signer, FirebaseBootstrap(gateway), down, sims, "n", "m", nowSeconds = { 1000 },
            ledger = ledger, cancelWork = { cancels++ }).pair(payload).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.StorageUnavailable, f.error)
        assertEquals("old", store.current?.deviceId); assertTrue(signer.log.isEmpty()); assertEquals(1, ledger.size()); assertEquals(0, cancels)
        assertTrue(api.requests.isEmpty())
    }

    @Test fun concurrentPairCallsAreSerialised() = runTest {
        var active = 0; var maxActive = 0
        val slowApi = object : PairingApi by api {
            override suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse {
                active++; maxActive = maxOf(maxActive, active)
                kotlinx.coroutines.delay(100)
                active--
                return api.register(serverUrl, request)
            }
        }
        val r = PairingRepository(slowApi, signer, FirebaseBootstrap(gateway), store, sims, "n", "m", nowSeconds = { 1000 })
        val a = async { r.pair(payload) }; val b = async { r.pair(payload) }
        a.await(); b.await()
        assertEquals(1, maxActive)
        assertEquals(2, api.requests.size)
    }
    @Test fun everyWipeForgetsContactsSyncState() = runTest {
        var forgotten = 0
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, deviceName = "n", model = "m", nowSeconds = { 1000 },
            forgetContacts = { forgotten++ })
        r.pair(payload); val afterPair = forgotten     // pairing wipes the old pairing first
        r.unpair(); assertEquals(afterPair + 1, forgotten)
        store.current = Pairing("dev", "a", "k", "https://sms.example.com", "PEM", null)
        r.removedByServer("dev"); assertEquals(afterPair + 2, forgotten)
    }

    /** Task 17: the inbound outbox (message content) and history progress belong to the old pairing too. */
    @Test fun everyWipeClearsTheInboundOutbox() = runTest {
        val dao = com.a42r.smsgateway.sms.FakeOutboxDao()
        val status = com.a42r.smsgateway.sms.InboundStatusStore(com.a42r.smsgateway.memKv())
        val outbox = com.a42r.smsgateway.sms.testOutbox(dao, status)
        var cancels = 0
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, deviceName = "n", model = "m", nowSeconds = { 1000 },
            cancelWork = { cancels++ }, forgetInbound = { outbox.clear(); status.clear() })
        outbox.record("old", listOf(com.a42r.smsgateway.sms.sms(1)))
        r.pair(payload)
        assertTrue(dao.outbox.isEmpty())
        outbox.record(store.current!!.deviceId, listOf(com.a42r.smsgateway.sms.sms(2)))
        r.unpair()
        assertTrue(dao.outbox.isEmpty()); assertTrue(dao.ledger.isEmpty()); assertEquals(null, status.lastInbound())
        store.current = Pairing("dev", "a", "k", "https://sms.example.com", "PEM", null)
        outbox.record("dev", listOf(com.a42r.smsgateway.sms.sms(3)))
        r.removedByServer("dev")
        assertTrue(dao.outbox.isEmpty()); assertTrue(cancels >= 3)
    }

    @Test fun aFailingInboundWipeNeverStopsTheRest() = runTest {
        val r = PairingRepository(api, signer, FirebaseBootstrap(gateway), store, sims, deviceName = "n", model = "m", nowSeconds = { 1000 },
            forgetInbound = { throw IllegalStateException("db") })
        r.pair(payload); r.unpair()
        assertEquals(null, store.current)
    }
}

/** Task 47: wipe because the server removed this phone. */
class PairingRemovedTest {
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val signer = FakeSigner()
    private val gateway = FakeGateway()
    private val store = FakeStore().apply { current = Pairing("dev", "auth", "pk", "https://sms.example.com", "pem", fcm, "tok") }
    private val ledger = com.a42r.smsgateway.data.JobLedger(com.a42r.smsgateway.memKv())
    private val state = com.a42r.smsgateway.data.GatewayState(com.a42r.smsgateway.memKv()) { 5L }
    private var cancels = 0
    private val repo = PairingRepository(FakeApi(), signer, FirebaseBootstrap(gateway), store, FakeSims(), "n", "m", nowSeconds = { 1000 },
        ledger = ledger, cancelWork = { cancels++ }, state = state)

    @Test fun wipesPairingLedgerWorkTokenAndSetsTheUnpairedMessage() = runTest {
        ledger.fail("j1", "x"); state.count("something"); state.pairingInvalid = true
        assertTrue(repo.removedByServer("dev"))
        assertNull(store.current); assertEquals(0, ledger.size()); assertEquals(1, cancels)
        assertTrue(signer.log.contains("delete")); assertTrue(gateway.log.contains("deleteApp") || gateway.log.contains("deleteToken"))
        assertTrue(state.removedFromServer); assertEquals(0, state.counter("something")); assertFalse(state.pairingInvalid)
    }

    @Test fun aDifferentOrMissingPairingIsNotWiped() = runTest {
        assertFalse(repo.removedByServer("someone-else")); assertEquals("dev", store.current?.deviceId); assertFalse(state.removedFromServer); assertEquals(0, cancels)
        store.current = null
        assertFalse(repo.removedByServer("dev")); assertFalse(state.removedFromServer)
    }

    @Test fun isIdempotent() = runTest {
        assertTrue(repo.removedByServer("dev")); assertFalse(repo.removedByServer("dev")); assertFalse(repo.removedByServer("dev"))
        assertEquals(1, cancels); assertEquals(1, signer.log.count { it == "delete" })
    }

    @Test fun twoConcurrentCallsMakeOneWipeAndNoCrash() = runTest {
        val a = async { repo.removedByServer("dev") }; val b = async { repo.removedByServer("dev") }
        assertEquals(1, listOf(a.await(), b.await()).count { it }); assertEquals(1, cancels); assertTrue(state.removedFromServer)
    }

    @Test fun aNewPairingClearsNothingByItselfButManualUnpairClearsTheMessage() = runTest {
        repo.removedByServer("dev"); assertTrue(state.removedFromServer)
        state.clear(); assertFalse(state.removedFromServer)
    }
}

/** Task 51 C1: a wipe that runs INSIDE a WorkManager worker cancels that worker (cancelWork); the wipe must still finish. */
class WipeSurvivesCancellationTest {
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val signer = FakeSigner()
    private val gateway = FakeGateway().apply { options = fcm }
    private val store = FakeStore().apply { current = Pairing("dev", "auth", "pk", "https://sms.example.com", "pem", fcm, "tok") }
    private val ledger = com.a42r.smsgateway.data.JobLedger(com.a42r.smsgateway.memKv())
    private val state = com.a42r.smsgateway.data.GatewayState(com.a42r.smsgateway.memKv()) { 5L }
    private var inboundCleared = false
    private var contactsCleared = false

    private fun repo(cancelWork: () -> Unit) = PairingRepository(FakeApi(), signer, FirebaseBootstrap(gateway), store, FakeSims(), "n", "m",
        nowSeconds = { 1000 }, ledger = ledger, cancelWork = cancelWork, state = state, forgetContacts = { contactsCleared = true },
        // A real suspension point, like the Room clear on Dispatchers.IO.
        forgetInbound = { kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { inboundCleared = true } })

    @Test fun deviceGoneWipeFinishesEvenWhenCancelWorkCancelsTheCallingWorker() = kotlinx.coroutines.runBlocking {
        ledger.fail("j1", "x")
        lateinit var worker: kotlinx.coroutines.Job
        val r = repo(cancelWork = { worker.cancel() })
        worker = launch(kotlinx.coroutines.Dispatchers.Default) { r.removedByServer("dev") }
        worker.join()
        assertNull("pairing cleared", store.current)
        assertTrue("removed-from-server message set", state.removedFromServer)
        assertTrue(signer.log.contains("delete")); assertEquals(0, ledger.size())
        assertTrue(inboundCleared); assertTrue(contactsCleared)
        assertTrue("FCM app released", gateway.log.contains("deleteApp"))
    }

    @Test fun userUnpairFinishesEvenIfTheCallerIsCancelledMidWipe() = kotlinx.coroutines.runBlocking {
        lateinit var caller: kotlinx.coroutines.Job
        val r = repo(cancelWork = {})
        caller = launch(kotlinx.coroutines.Dispatchers.Default) { r.unpair() }
        // cancel as soon as the wipe is past its first suspension point
        while (!inboundCleared && caller.isActive) kotlinx.coroutines.yield()
        caller.cancel(); caller.join()
        assertNull(store.current); assertTrue(signer.log.contains("delete"))
    }

    @Test fun storeIsClearedBeforeAnythingElseAndWorkIsCancelledLast() = kotlinx.coroutines.runBlocking {
        val order = mutableListOf<String>()
        val s = object : com.a42r.smsgateway.data.PairingStore by store {
            override fun clear(): Boolean { order += "store"; return store.clear() }
        }
        val sig = object : com.a42r.smsgateway.device.DeviceSigner by signer { override fun delete() { order += "signer"; signer.delete() } }
        val r = PairingRepository(FakeApi(), sig, FirebaseBootstrap(gateway), s, FakeSims(), "n", "m", nowSeconds = { 1000 },
            ledger = ledger, cancelWork = { order += "work" }, state = state, forgetContacts = { order += "contacts" }, forgetInbound = { order += "inbound" })
        r.removedByServer("dev")
        assertEquals("store", order.first()); assertEquals("signer", order[1]); assertEquals("work", order.last())
    }

    @Test fun aThrowingKeystoreDeleteDoesNotStopTheWipe() = kotlinx.coroutines.runBlocking {
        val sig = object : com.a42r.smsgateway.device.DeviceSigner by signer { override fun delete() { throw java.security.KeyStoreException("busy") } }
        var cancelled = false
        val r = PairingRepository(FakeApi(), sig, FirebaseBootstrap(gateway), store, FakeSims(), "n", "m", nowSeconds = { 1000 },
            ledger = ledger, cancelWork = { cancelled = true }, state = state)
        assertTrue(r.removedByServer("dev"))
        assertNull(store.current); assertTrue(state.removedFromServer); assertTrue(cancelled)
    }

    @Test fun aHangingTokenDeletionIsBoundedAndTheAppIsStillDeleted() = kotlinx.coroutines.runBlocking {
        val hanging = object : com.a42r.smsgateway.fcm.FirebaseGateway by gateway {
            override suspend fun deleteToken() { kotlinx.coroutines.delay(60_000) }
        }
        val r = PairingRepository(FakeApi(), signer, FirebaseBootstrap(hanging, tokenDeleteTimeoutMs = 50), store, FakeSims(), "n", "m",
            nowSeconds = { 1000 }, state = state)
        val t0 = System.nanoTime()
        assertTrue(kotlinx.coroutines.withTimeout(5_000) { r.removedByServer("dev") })
        assertTrue("bounded", (System.nanoTime() - t0) / 1_000_000 < 5_000)
        assertTrue(gateway.log.contains("deleteApp")); assertNull(store.current)
    }

    /** I2: with an app scope the doorbell path only does the local wipe; the token deletion and work cancel follow in the background. */
    @Test fun withAnAppScopeTheSlowPartRunsInTheBackgroundAndNeverTouchesANewPairing() = kotlinx.coroutines.runBlocking {
        val gate = kotlinx.coroutines.CompletableDeferred<Unit>()
        val slow = object : com.a42r.smsgateway.fcm.FirebaseGateway by gateway {
            override suspend fun deleteToken() { gate.await(); gateway.deleteToken() }
        }
        var cancels = 0
        val scope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Default)
        val r = PairingRepository(FakeApi(), signer, FirebaseBootstrap(slow), store, FakeSims(), "n", "m", nowSeconds = { 1000 },
            cancelWork = { cancels++ }, state = state, appScope = scope)
        assertTrue(kotlinx.coroutines.withTimeout(5_000) { r.removedByServer("dev") })          // returns while deleteToken is still blocked
        assertNull(store.current); assertTrue(state.removedFromServer); assertEquals(0, cancels)
        gate.complete(Unit)
        r.awaitBackgroundWipe()
        assertTrue(gateway.log.contains("deleteApp")); assertEquals(1, cancels)
        scope.cancel()
    }
}
