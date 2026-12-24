package com.a42r.smsgateway.net

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

class GatewayApiTest {
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 5_000L })
    }
    @After fun down() { server.shutdown() }

    private fun manifest(extra: String = "") =
        """{"challenge":"Y2g=","job_id":"job-1","lease_expires":${now + 120},"sim_subscription_id":3,"text":"hi é","to":"+61412345678"$extra}"""

    private fun signed(body: String) = MockResponse().setBody(body).setHeader("X-Manifest-Signature", TestServerKey.sign(body.toByteArray()))

    @Test fun pullSendsSignedEmptyPostAndParsesManifest() = runTest {
        server.enqueue(signed(manifest()))
        val job = api.pullJob()!!
        assertEquals(SignedJob("job-1", "+61412345678", "hi é", 3, now + 120, "Y2g=", serverDateS = job.serverDateS, receivedAtMs = 5_000L), job)
        assertEquals(5_000L, job.receivedAtMs); assertNull(job.serverDateS)        // no Date header in this response
        val r = server.takeRequest()
        assertEquals("POST", r.method); assertEquals("/api/v1/device/jobs/pull", r.path)
        assertEquals(0, r.bodySize)
        assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization"))
        assertEquals(now.toString(), r.getHeader("X-Device-Timestamp"))
        val msg = DeviceAuthHeaders.message("POST", "/api/v1/device/jobs/pull", ByteArray(0), now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun nullSimSubscriptionAllowed() = runTest {
        server.enqueue(signed(manifest().replace("\"sim_subscription_id\":3", "\"sim_subscription_id\":null")))
        assertNull(api.pullJob()!!.simSubscriptionId)
    }

    @Test fun noContentMeansNoJob() = runTest {
        server.enqueue(MockResponse().setResponseCode(204))
        assertNull(api.pullJob())
    }

    @Test fun tamperedBodyDiscarded() = runTest {
        val good = manifest()
        val tampered = good.replace("+61412345678", "+61499999999")
        server.enqueue(MockResponse().setBody(tampered).setHeader("X-Manifest-Signature", TestServerKey.sign(good.toByteArray())))
        try { api.pullJob(); fail() } catch (e: ManifestSignatureException) { /* expected */ }
        assertEquals(1, state.counter("manifest_bad_signature"))
    }

    @Test fun missingOrGarbageSignatureDiscarded() = runTest {
        server.enqueue(MockResponse().setBody(manifest()))
        try { api.pullJob(); fail() } catch (e: ManifestSignatureException) {}
        server.enqueue(MockResponse().setBody(manifest()).setHeader("X-Manifest-Signature", "%%%"))
        try { api.pullJob(); fail() } catch (e: ManifestSignatureException) {}
    }

    @Test fun incompleteManifestDiscarded() = runTest {
        val body = """{"job_id":"j","to":"+1","lease_expires":1}"""
        server.enqueue(signed(body))
        try { api.pullJob(); fail() } catch (e: ManifestSignatureException) {}
    }

    @Test fun unauthorizedMarksPairingInvalid() = runTest {
        server.enqueue(MockResponse().setResponseCode(401))
        try { api.pullJob(); fail() } catch (e: PairingInvalidException) {}
        assertTrue(state.pairingInvalid)
    }

    @Test fun serverErrorAndNetworkAreIoErrorsWithoutRetryInsideApi() = runTest {
        server.enqueue(MockResponse().setResponseCode(503))
        try { api.pullJob(); fail() } catch (e: GatewayIoException) {}
        assertEquals(1, server.requestCount)
    }

    @Test fun redirectsAreNotFollowed() = runTest {
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", server.url("/elsewhere").toString()))
        try { api.pullJob(); fail() } catch (e: GatewayIoException) {}
        assertEquals(1, server.requestCount)
    }

    @Test fun cleartextRefusedByDefault() = runTest {
        val strict = OkHttpGatewayApi(store, signer, state, now = { now })
        try { strict.pullJob(); fail() } catch (e: InsecureServerException) {}
        assertEquals(0, server.requestCount)
    }

    @Test fun notPaired() = runTest {
        store.current = null
        try { api.pullJob(); fail() } catch (e: NotPairedException) {}
    }

    @Test fun reportSignsExactBodyAndSendsContract() = runTest {
        server.enqueue(MockResponse().setBody("""{"id":"job-1","state":"sent"}"""))
        val out = api.report("job-1", "sent", Segments(3, 3, 0, 0), null)
        assertEquals(ReportOutcome.Accepted, out)
        val r = server.takeRequest()
        assertEquals("/api/v1/device/jobs/job-1/report", r.path)
        val body = r.body.readByteArray()
        val o = Json.parseToJsonElement(String(body)).jsonObject
        assertEquals("sent", o["state"]!!.jsonPrimitive.content)
        val seg = o["segments"]!!.jsonObject
        assertEquals(listOf("3", "3", "0", "0"), listOf("total", "sent", "delivered", "failed").map { seg[it]!!.jsonPrimitive.content })
        assertTrue(!o.containsKey("reason"))
        val msg = DeviceAuthHeaders.message("POST", "/api/v1/device/jobs/job-1/report", body, now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun reportFailedCarriesReason() = runTest {
        server.enqueue(MockResponse().setBody("{}"))
        api.report("job-1", "failed", null, "permission_denied")
        val o = Json.parseToJsonElement(server.takeRequest().body.readUtf8()).jsonObject
        assertEquals("permission_denied", o["reason"]!!.jsonPrimitive.content)
        assertTrue(!o.containsKey("segments"))
    }

    @Test fun reportOutcomes() = runTest {
        for ((code, expected) in listOf(
            409 to ReportOutcome.Rejected(409), 403 to ReportOutcome.Rejected(403), 404 to ReportOutcome.Rejected(404),
            422 to ReportOutcome.Rejected(422), 500 to ReportOutcome.RetryLater, 503 to ReportOutcome.RetryLater)) {
            server.enqueue(MockResponse().setResponseCode(code))
            assertEquals("code $code", expected, api.report("job-1", "sent", null, null))
        }
        server.enqueue(MockResponse().setResponseCode(401))
        try { api.report("job-1", "sent", null, null); fail() } catch (e: PairingInvalidException) {}
        server.shutdown()
        assertEquals(ReportOutcome.RetryLater, api.report("job-1", "sent", null, null))
    }

    // ---- PUT /api/v1/device/fcm-token ----
    @Test fun fcmTokenPutIsSignedWithPutMethodAndBody() = runTest {
        server.enqueue(MockResponse().setBody("""{"ok":true,"status":"online"}"""))
        assertEquals(TokenUpdateOutcome.Ok, api.updateFcmToken("NEWTOKEN-0123456789012345"))
        val r = server.takeRequest()
        assertEquals("PUT", r.method); assertEquals("/api/v1/device/fcm-token", r.path)
        val bytes = r.body.readByteArray()
        assertEquals("""{"fcm_token":"NEWTOKEN-0123456789012345"}""", String(bytes))
        val msg = DeviceAuthHeaders.message("PUT", "/api/v1/device/fcm-token", bytes, now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
        assertEquals("application/json", r.getHeader("Content-Type")!!.substringBefore(";"))
    }

    @Test fun fcmTokenStatusMapping() = runTest {
        server.enqueue(MockResponse().setResponseCode(422).setBody("{}"))
        assertEquals(TokenUpdateOutcome.Rejected(422), api.updateFcmToken("t"))
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "5"))
        assertEquals(TokenUpdateOutcome.RetryLater, api.updateFcmToken("t"))
        server.enqueue(MockResponse().setResponseCode(503))
        assertEquals(TokenUpdateOutcome.RetryLater, api.updateFcmToken("t"))
        server.enqueue(MockResponse().setResponseCode(401))
        try { api.updateFcmToken("t"); fail() } catch (e: PairingInvalidException) { assertTrue(state.pairingInvalid) }
    }

    // ---- B1 ----
    @Test fun dateHeaderBecomesTheServerClockReference() = runTest {
        server.enqueue(signed(manifest()).setHeader("Date", "Thu, 24 Dec 2026 10:00:00 GMT"))
        val job = api.pullJob()!!
        assertEquals(java.time.Instant.parse("2026-12-24T10:00:00Z").epochSecond, job.serverDateS)
        assertEquals(5_000L, job.receivedAtMs)
    }

    // ---- B5 ----
    @Test fun chunkedBodyOverTheCapIsRefusedWithoutBuffering() = runTest {
        server.enqueue(MockResponse().setChunkedBody("x".repeat(200_000), 4096).setHeader("X-Manifest-Signature", "AAAA"))
        try { api.pullJob(); fail() } catch (e: GatewayIoException) { assertEquals("manifest_too_large", e.message) }
    }

    @Test fun manifestJustUnderTheCapStillParses() = runTest {
        val text = "x".repeat(60_000)
        server.enqueue(signed(manifest().replace("hi é", text)).also { })
        assertEquals(60_000, api.pullJob()!!.text.length)
    }

    @Test fun pairingInvalidIsClearedByAny2xx() = runTest {
        state.pairingInvalid = true
        server.enqueue(MockResponse().setResponseCode(204)); api.pullJob()
        assertTrue(!state.pairingInvalid)
        state.pairingInvalid = true
        server.enqueue(MockResponse().setBody("{}")); api.report("job-1", "sent", null, null)
        assertTrue(!state.pairingInvalid)
    }

    @Test fun pairingInvalidSurvivesNon2xx() = runTest {
        state.pairingInvalid = true
        server.enqueue(MockResponse().setResponseCode(503))
        try { api.pullJob() } catch (e: GatewayIoException) {}
        assertTrue(state.pairingInvalid)
    }
}
