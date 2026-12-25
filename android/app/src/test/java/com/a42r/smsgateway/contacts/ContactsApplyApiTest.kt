package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.heartbeat.HeartbeatCollector
import com.a42r.smsgateway.heartbeat.HeartbeatStore
import com.a42r.smsgateway.heartbeat.HeartbeatRunner
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.heartbeat.FakeSources
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.ContactChangesOutcome
import com.a42r.smsgateway.net.ContactResultsOutcome
import com.a42r.smsgateway.net.DeviceGoneHandler
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.pairing.FakeSims
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.sms.FakeApi
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/** Task 59: the two signed device calls and the heartbeat flag, against a mock server (docs/api.md). */
class ContactsApplyApiTest {
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val gone = mutableListOf<String>()
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 0L }, deviceGone = DeviceGoneHandler { gone += it })
    }
    @After fun down() { server.shutdown() }

    @Test fun fetchIsASignedGetWithTheQueryInTheSignature() = runTest {
        server.enqueue(MockResponse().setBody(applyVectors()["changes_response"].toString()))
        val out = api.fetchContactChanges(100, "7") as ContactChangesOutcome.Ok
        assertEquals(3, out.page.changes.size)
        val r = server.takeRequest()
        assertEquals("GET", r.method); assertEquals("/api/v1/device/contacts/changes?limit=100&cursor=7", r.path)
        assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization"))
        val msg = DeviceAuthHeaders.message("GET", "/api/v1/device/contacts/changes?limit=100&cursor=7", ByteArray(0), now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun fetchWithoutCursorOmitsIt() = runTest {
        server.enqueue(MockResponse().setBody("""{"changes":[],"next_cursor":null,"server_time":1}"""))
        api.fetchContactChanges(500, null)
        assertEquals("/api/v1/device/contacts/changes?limit=100", server.takeRequest().path)     // the server's maximum
    }

    @Test fun fetchMapsStatusCodes() = runTest {
        fun outcome(r: MockResponse): ContactChangesOutcome { server.enqueue(r); return kotlinx.coroutines.runBlocking { api.fetchContactChanges(100, null) } }
        assertEquals(ContactChangesOutcome.RateLimited(60), outcome(MockResponse().setResponseCode(429).setHeader("Retry-After", "60")))
        assertEquals(ContactChangesOutcome.RetryLater(503), outcome(MockResponse().setResponseCode(503)))
        assertEquals(ContactChangesOutcome.Rejected(403), outcome(MockResponse().setResponseCode(403)))
        assertEquals(ContactChangesOutcome.RetryLater(200), outcome(MockResponse().setBody("not the server's answer")))
    }

    @Test fun postSendsTheResultBodyAndMapsStatusCodes() = runTest {
        server.enqueue(MockResponse().setBody(applyVectors()["result_response"].toString()))
        assertEquals(ContactResultsOutcome.Ok, api.postContactChangeResults(listOf(ContactChangeResult.applied("a", "k1"))))
        val r = server.takeRequest()
        assertEquals("POST", r.method); assertEquals("/api/v1/device/contacts/changes/result", r.path)
        assertEquals("""{"results":[{"id":"a","state":"applied","new_lookup_key":"k1"}]}""", r.body.readUtf8())
        fun outcome(m: MockResponse): ContactResultsOutcome { server.enqueue(m); return kotlinx.coroutines.runBlocking { api.postContactChangeResults(listOf(ContactChangeResult.failed("a", "error"))) } }
        assertEquals(ContactResultsOutcome.Rejected(422), outcome(MockResponse().setResponseCode(422).setBody("""{"error":"bad_result"}""")))
        assertEquals(ContactResultsOutcome.RateLimited(null), outcome(MockResponse().setResponseCode(429)))
        assertEquals(ContactResultsOutcome.RetryLater(502), outcome(MockResponse().setResponseCode(502)))
    }

    @Test fun deviceGoneWipesThroughTheSharedHandler() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_unknown"}"""))
        try { api.fetchContactChanges(100, null); fail() } catch (e: DeviceRemovedException) {}
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_revoked"}"""))
        try { api.postContactChangeResults(listOf(ContactChangeResult.failed("a", "error"))); fail() } catch (e: DeviceRemovedException) {}
        assertEquals(listOf("dev", "dev"), gone)
    }

    @Test fun heartbeatAnswerCarriesThePendingFlag() = runTest {
        val payload = com.a42r.smsgateway.heartbeat.HeartbeatCollector(FakeSources(), FakeSims()) { 3600 }.collect()
        server.enqueue(MockResponse().setBody("""{"server_time":5,"interval_s":3600,"contacts_changes_pending":true}"""))
        assertEquals(HeartbeatOutcome.Ok(5, 3600, true), api.heartbeat(payload))
        server.enqueue(MockResponse().setBody("""{"server_time":5,"interval_s":3600}"""))
        assertEquals(HeartbeatOutcome.Ok(5, 3600, false), api.heartbeat(payload))
        server.enqueue(MockResponse().setBody("""{"server_time":5,"contacts_changes_pending":"true"}"""))
        assertEquals(false, (api.heartbeat(payload) as HeartbeatOutcome.Ok).contactsChangesPending)
    }

    @Test fun heartbeatRunnerQueuesTheApplyWorkOnlyWhenTheServerSaysChangesWait() = runTest {
        val fake = FakeApi(); var queued = 0
        val runner = HeartbeatRunner({ TokenSyncResult.Unchanged }, {}, fake, HeartbeatCollector(FakeSources(), FakeSims()) { 3600 }, HeartbeatStore(MemoryKv()) { 1L },
            now = { 1L }, onContactsChangesPending = { queued++ })
        runner.run(0); assertEquals(0, queued)
        fake.heartbeatResult = HeartbeatOutcome.Ok(1L, 3600, true); runner.run(0); assertEquals(1, queued)
        fake.heartbeatResult = HeartbeatOutcome.RetryLater(503); runner.run(0); assertEquals(1, queued)
    }
}
