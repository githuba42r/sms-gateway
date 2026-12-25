package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.fcm.FcmOptions
import com.a42r.smsgateway.fcm.FirebaseBootstrap
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.Executors

/** Task 69: B1 (key generation must never crash or wipe a working pairing), H1 (off the caller's thread), M4 (unpair while unreadable). */
class PairingKeySafetyTest {
    private val fcm = FcmOptions("proj-a", "1:1:android:a", "key-a", "1")
    private val payload = PairingPayload(1, "https://sms.example.com", "SERVERPEM", "tok123", 2000, fcm)
    private val old = Pairing("old", "a", "b", "https://old.example.com", "pem", fcm)
    private val api = FakeApi()
    private val gateway = FakeGateway()
    private val store = FakeStore()
    private val ledger = com.a42r.smsgateway.data.JobLedger(com.a42r.smsgateway.memKv())
    private var cancels = 0

    private fun repo(signer: com.a42r.smsgateway.device.DeviceSigner, s: com.a42r.smsgateway.data.PairingStore = store,
                     io: kotlin.coroutines.CoroutineContext = kotlin.coroutines.EmptyCoroutineContext) =
        PairingRepository(api, signer, FirebaseBootstrap(gateway), s, FakeSims(), "n", "m", nowSeconds = { 1000 },
            ledger = ledger, cancelWork = { cancels++ }, io = io)

    /** NoSuchMethodError is what API 26/27 throws for setIsStrongBoxBacked: an Error, not an Exception. */
    private class ThrowingSigner(private val onPreflight: Throwable? = null, private val onGenerate: Throwable? = null,
                                 private val onSign: Throwable? = null, private val inner: FakeSigner = FakeSigner()) :
        com.a42r.smsgateway.device.DeviceSigner by inner {
        val log get() = inner.log
        override fun preflight() { inner.log += "preflight"; onPreflight?.let { throw it } }
        override fun generate(): String { onGenerate?.let { inner.log += "generate!"; throw it }; return inner.generate() }
        override fun sign(data: ByteArray): String { onSign?.let { throw it }; return inner.sign(data) }
    }

    @Test fun aKeystoreThatCannotMakeKeysFailsBeforeTheOldPairingIsTouched() = runTest {
        store.current = old; ledger.fail("j", "x")
        val signer = ThrowingSigner(onPreflight = NoSuchMethodError("setIsStrongBoxBacked"))
        val f = repo(signer).pair(payload).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.KeyFailed, f.error)
        assertEquals(old, store.current); assertEquals(listOf("preflight"), signer.log)       // no delete, no generate
        assertEquals(1, ledger.size()); assertEquals(0, cancels); assertTrue(gateway.log.isEmpty()); assertTrue(api.requests.isEmpty())
    }

    @Test fun anErrorFromGenerateIsAFailureNotACrash() = runTest {
        store.current = old
        val signer = ThrowingSigner(onGenerate = NoSuchMethodError("x"))
        val f = repo(signer).pair(payload).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.KeyFailed, f.error); assertNull(store.current); assertTrue(api.requests.isEmpty())
    }

    @Test fun anErrorFromSignIsAFailureNotACrash() = runTest {
        val f = repo(ThrowingSigner(onSign = LinkageError("x"))).pair(payload).exceptionOrNull() as PairingFailure
        assertEquals(PairingError.KeyFailed, f.error); assertNull(store.current); assertTrue(api.requests.isEmpty())
    }

    @Test fun preflightRunsBeforeTheWipeAndTheNewKey() = runTest {
        store.current = old
        val signer = ThrowingSigner()
        assertTrue(repo(signer).pair(payload).isSuccess)
        assertEquals(listOf("preflight", "delete", "generate"), signer.log)
    }

    @Test fun pairUnpairAndRemovalRunOnTheInjectedDispatcher() = runTest {
        val pool = Executors.newSingleThreadExecutor { r -> Thread(r, "test-io") }
        @OptIn(ExperimentalCoroutinesApi::class)
        val io = pool.asCoroutineDispatcher()
        try {
            val threads = mutableListOf<String>()
            val signer = object : com.a42r.smsgateway.device.DeviceSigner by FakeSigner() {
                override fun generate(): String { threads += Thread.currentThread().name; return "PUBPEM" }
                override fun delete() { threads += Thread.currentThread().name }
            }
            val r = repo(signer, io = io)
            assertTrue(r.pair(payload).isSuccess)
            assertTrue(r.unpair().isSuccess)
            store.current = old; assertTrue(r.removedByServer("old"))
            assertTrue(threads.isNotEmpty()); assertTrue(threads.toString(), threads.all { it == "test-io" })
        } finally { io.close() }
    }

    @Test fun unpairIsRefusedWhileSecureStorageIsUnreadable() = runTest {
        store.current = old; ledger.fail("j", "x")
        val signer = FakeSigner().apply { exists = true }
        val down = object : com.a42r.smsgateway.data.PairingStore by store { override val available = false }
        val f = repo(signer, down).unpair().exceptionOrNull() as PairingFailure
        assertEquals(PairingError.StorageUnavailable, f.error)
        assertTrue(signer.exists); assertTrue(signer.log.isEmpty()); assertEquals(old, store.current)
        assertEquals(1, ledger.size()); assertEquals(0, cancels)
    }

    @Test fun aClearThatFailsKeepsTheDeviceKey() = runTest {
        store.current = old; store.clearFails = true
        val signer = FakeSigner().apply { exists = true }
        repo(signer).unpair()
        assertEquals(old, store.current); assertTrue(signer.exists); assertFalse(signer.log.contains("delete"))
    }
}
