package com.a42r.smsgateway.net

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.data.AccountInfo
import com.a42r.smsgateway.data.EncryptedPairingStore
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.AccountLabel
import com.a42r.smsgateway.pairing.AccountSync
import com.a42r.smsgateway.pairing.AccountSyncResult
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 51 U2: `GET /api/v1/device/account` (signed device call, shared 401 handler) and the cached account row. */
class AccountApiTest {
    private val server = MockWebServer().apply { start() }
    private val signer = JcaTestSigner()
    private val store = EncryptedPairingStore(MemoryKv()).apply {
        save(Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), "PEM", null, "tok", accountDisplay = "ph…@a.net"))
    }
    private val state = GatewayState(memKv()) { 0L }
    private val gone = mutableListOf<String>()
    private val now = 1_800_000_000L
    private val api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 0L },
        deviceGone = DeviceGoneHandler { gone += it; store.clear() })
    private var clock = 1_000_000_000L
    private val sync = AccountSync(api, store) { clock }
    @After fun down() { runCatching { server.shutdown() } }

    private fun ok(email: String? = "phil@aspedia.net") = MockResponse().setHeader("Cache-Control", "no-store").setBody(
        """{"account_id":"acc_123","email":${email?.let { "\"$it\"" } ?: "null"},"username":"philg","display":"ph…@a.net"}""")

    @Test fun signedGetOfTheOwnAccount() = runTest {
        server.enqueue(ok())
        assertEquals(AccountOutcome.Ok(AccountInfo("acc_123", "phil@aspedia.net", "philg")), api.account())
        val r = server.takeRequest()
        assertEquals("GET", r.method); assertEquals("/api/v1/device/account", r.path); assertEquals(0L, r.bodySize)
        assertEquals(now.toString(), r.getHeader("X-Device-Timestamp"))
        assertTrue(signer.verify(DeviceAuthHeaders.message("GET", "/api/v1/device/account", ByteArray(0), now).toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun afterPairingTheAccountIsFetchedOnceAndShownAsEmailAndUsername() = runTest {
        server.enqueue(ok())
        assertEquals(AccountSyncResult.Updated, sync.refreshIfStale())
        assertEquals("phil@aspedia.net (philg)", AccountLabel.of(store.load()!!))
        assertEquals(AccountSyncResult.Fresh, sync.refreshIfStale()); assertEquals(1, server.requestCount)
        assertEquals("smsgwd_secret", store.load()!!.deviceAuth)             // the rest of the pairing is untouched
    }

    @Test fun withoutAnEmailTheAccountIdIsShown() = runTest {
        server.enqueue(ok(email = null)); sync.refreshIfStale()
        assertEquals("acc_123", AccountLabel.of(store.load()!!))
    }

    @Test fun refreshedAfter24Hours() = runTest {
        server.enqueue(ok()); sync.refreshIfStale()
        clock += 23 * 3_600_000L; assertEquals(AccountSyncResult.Fresh, sync.refreshIfStale())
        clock += 2 * 3_600_000L; server.enqueue(ok(email = "new@x.org")); assertEquals(AccountSyncResult.Updated, sync.refreshIfStale())
        assertEquals("new@x.org (philg)", AccountLabel.of(store.load()!!)); assertEquals(2, server.requestCount)
    }

    @Test fun beforeAnyFetchOrWhenItFailsTheMaskedDisplayIsShown() = runTest {
        assertEquals("ph…@a.net", AccountLabel.of(store.load()!!))
        for (r in listOf(MockResponse().setResponseCode(500), MockResponse().setResponseCode(429).setHeader("Retry-After", "60"),
                MockResponse().setResponseCode(404), MockResponse().setBody("not json"), MockResponse().setBody("""{"email":"x@y"}"""),
                MockResponse().setBody("""{"account_id":"a","pad":"""" + "x".repeat(10_000) + "\"}"),
                MockResponse().setResponseCode(401).setBody("""{"error":"device authentication failed"}"""),
                MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START))) {
            server.enqueue(r)
            assertEquals(AccountSyncResult.Failed, sync.refreshIfStale())
        }
        assertEquals("ph…@a.net", AccountLabel.of(store.load()!!)); assertTrue(gone.isEmpty())
    }

    @Test fun aFailedRefreshKeepsTheCachedAccount() = runTest {
        server.enqueue(ok()); sync.refreshIfStale()
        clock += 25 * 3_600_000L; server.enqueue(MockResponse().setResponseCode(503))
        assertEquals(AccountSyncResult.Failed, sync.refreshIfStale())
        assertEquals("phil@aspedia.net (philg)", AccountLabel.of(store.load()!!))
    }

    @Test fun deviceUnknownGoesThroughTheSharedWipeAndStoresNothing() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_unknown"}"""))
        assertEquals(AccountSyncResult.Removed, sync.refreshIfStale())
        assertEquals(listOf("dev"), gone); assertNull(store.load()); assertFalse(state.pairingInvalid)
    }

    @Test fun notPairedMakesNoCall() = runTest {
        store.clear(); assertEquals(AccountSyncResult.NotPaired, sync.refreshIfStale()); assertEquals(0, server.requestCount)
    }

    @Test fun theCacheIsOneBlobWriteForTheNamedDeviceOnlyAndGoesWithTheWipe() {
        assertFalse(store.updateAccount("other", AccountInfo("x", null, null), 1L))
        assertTrue(store.updateAccount("dev", AccountInfo("acc", "e@x", "u"), 5L))
        assertEquals(AccountInfo("acc", "e@x", "u"), store.load()!!.account); assertEquals(5L, store.load()!!.accountAtMs)
        store.clear(); assertNull(store.load())
    }

    @Test fun overlongOrControlCharacterFieldsAreNotShown() = runTest {
        server.enqueue(MockResponse().setBody("""{"account_id":"acc","email":"${"e".repeat(300)}@x","username":"a\u0007b"}"""))
        sync.refreshIfStale()
        assertEquals("acc", AccountLabel.of(store.load()!!))
    }
}
