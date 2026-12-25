package com.a42r.smsgateway.mms

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.heartbeat.HeartbeatPayload
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.DeviceGoneHandler
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.ManifestSignatureException
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.pairing.OkHttpPairingApi
import com.a42r.smsgateway.pairing.RegisterRequest
import com.a42r.smsgateway.pairing.SimInfo
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayInputStream
import java.io.InputStream

/** The MMS calls against a fake server (MockWebServer): the wire shapes of docs/superpowers/specs/2026-12-25-mms-design.md 3.5. */
class MmsApiTest {
    @get:Rule val tmp = TemporaryFolder()
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val state = GatewayState(memKv()) { 0L }
    private val now = 1_800_000_000L
    private var gone: String? = null
    private lateinit var api: OkHttpGatewayApi

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, state, now = { now }, allowInsecure = true, elapsedMs = { 5_000L }, deviceGone = DeviceGoneHandler { gone = it })
    }
    @After fun down() { server.shutdown() }

    private fun json(r: okhttp3.mockwebserver.RecordedRequest) = Json.parseToJsonElement(r.body.readUtf8()).jsonObject
    private fun item(parts: List<MmsPartDecl> = emptyList()) = MmsUploadItem("k1", "in", "+61400000001", "hi", 2, 1_700_000_000_000L, "Sub", listOf("+61411111111"), "<m@x>", parts)
    private val id = "a".repeat(64)

    // ---- upload metadata ----
    @Test fun metadataJsonCarriesTheMmsFieldsAndTheDeclaredParts() = runTest {
        server.enqueue(MockResponse().setBody("""{"acked":["k1"],"parts_needed":{"k1":[0,2]}}"""))
        val out = api.uploadMms(listOf(item(listOf(MmsPartDecl(0, "image/jpeg", 123, "p.jpg", "content", null), MmsPartDecl(2, "image/jpeg", 9, null, "thumb", 0)))))
        assertEquals(MmsMetaOutcome.Ok(listOf("k1"), mapOf("k1" to listOf(0, 2))), out)
        val r = server.takeRequest(); assertEquals("POST", r.method); assertEquals("/api/v1/device/messages", r.path)
        val m = json(r)["messages"]!!.jsonArray.single().jsonObject
        assertEquals("mms", m["kind"]!!.jsonPrimitive.content); assertEquals("Sub", m["subject"]!!.jsonPrimitive.content); assertEquals("<m@x>", m["mms_message_id"]!!.jsonPrimitive.content)
        assertEquals("+61411111111", m["participants"]!!.jsonArray.single().jsonPrimitive.content); assertEquals("hi", m["body"]!!.jsonPrimitive.content)
        val parts = m["parts"]!!.jsonArray.map { it.jsonObject }
        assertEquals(listOf("content", "thumb"), parts.map { it["role"]!!.jsonPrimitive.content }); assertEquals("0", parts[1]["thumb_of"]!!.jsonPrimitive.content)
        assertEquals("p.jpg", parts[0]["name"]!!.jsonPrimitive.content); assertFalse(parts[1].containsKey("name")); assertFalse(parts[0].containsKey("thumb_of"))
    }

    @Test fun optionalFieldsAreOmittedWhenAbsent() = runTest {
        server.enqueue(MockResponse().setBody("""{"acked":[]}"""))
        api.uploadMms(listOf(MmsUploadItem("k", "out", "+614", "", null, 1, null, emptyList(), null, emptyList())))
        val m = json(server.takeRequest())["messages"]!!.jsonArray.single().jsonObject
        assertFalse(m.containsKey("subject")); assertFalse(m.containsKey("participants")); assertFalse(m.containsKey("mms_message_id")); assertEquals("[]", m["parts"]!!.jsonArray.toString())
    }

    @Test fun metadataSignatureCoversTheBody() = runTest {
        server.enqueue(MockResponse().setBody("""{"acked":["k1"]}"""))
        api.uploadMms(listOf(item()))
        val r = server.takeRequest(); val body = r.body.readByteArray()
        assertTrue(signer.verify(DeviceAuthHeaders.message("POST", "/api/v1/device/messages", body, now).toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun metadataStatusMapping() = runTest {
        suspend fun call(r: MockResponse): MmsMetaOutcome { server.enqueue(r); return api.uploadMms(listOf(item())) }
        assertEquals(MmsMetaOutcome.Duplicate, call(MockResponse().setResponseCode(409).setBody("""{"error":"duplicate"}""")))
        assertEquals(MmsMetaOutcome.Rejected(409), call(MockResponse().setResponseCode(409).setBody("""{"error":"conflict"}""")))
        assertEquals(MmsMetaOutcome.TooLarge, call(MockResponse().setResponseCode(413)))
        assertEquals(MmsMetaOutcome.Invalid(1, "bad_address"), call(MockResponse().setResponseCode(422).setBody("""{"error":"bad_address","detail":"messages[1]"}""")))
        assertEquals(MmsMetaOutcome.RateLimited(7), call(MockResponse().setResponseCode(429).setHeader("Retry-After", "7")))
        assertEquals(MmsMetaOutcome.RetryLater(503), call(MockResponse().setResponseCode(503)))
        assertEquals(MmsMetaOutcome.Rejected(403), call(MockResponse().setResponseCode(403)))
        assertEquals(MmsMetaOutcome.Ok(emptyList(), emptyMap()), call(MockResponse().setBody("not json")))
        server.enqueue(MockResponse().setResponseCode(401)); try { api.uploadMms(listOf(item())); fail() } catch (e: PairingInvalidException) {}
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"error":"device_revoked"}""")); try { api.uploadMms(listOf(item())); fail() } catch (e: DeviceRemovedException) {}
        assertEquals("dev", gone)
    }

    // ---- part upload ----
    private fun body(b: ByteArray, size: Long = b.size.toLong(), open: () -> InputStream = { ByteArrayInputStream(b) }) = object : PartBody {
        override val size = size; override val sha256Hex = sha256(b); override fun open() = open()
    }

    @Test fun partIsPutRawWithItsDigestInTheSignature() = runTest {
        server.enqueue(MockResponse().setBody("""{"stored":true}"""))
        val bytes = ByteArray(40_000) { (it * 7).toByte() }
        assertEquals(PartOutcome.Stored, api.putPart(id, 3, body(bytes)))
        val r = server.takeRequest()
        assertEquals("PUT", r.method); assertEquals("/api/v1/device/messages/$id/parts/3", r.path); assertEquals("application/octet-stream", r.getHeader("Content-Type"))
        assertEquals(bytes.size.toLong(), r.getHeader("Content-Length")!!.toLong()); assertArrayEquals(bytes, r.body.readByteArray())
        val msg = DeviceAuthHeaders.messageWithDigest("PUT", "/api/v1/device/messages/$id/parts/3", sha256(bytes), now)
        assertTrue(signer.verify(msg.toByteArray(), r.getHeader("X-Device-Signature")!!))
        assertEquals("Bearer smsgwd_secret", r.getHeader("Authorization"))
    }

    @Test fun partStatusMapping() = runTest {
        suspend fun call(r: MockResponse): PartOutcome { server.enqueue(r); return api.putPart(id, 0, body(byteArrayOf(1))) }
        assertEquals(PartOutcome.Stored, call(MockResponse().setBody("""{"duplicate":true}""")))
        assertEquals(PartOutcome.Deleted, call(MockResponse().setResponseCode(410).setBody("""{"error":"deleted"}""")))
        assertEquals(PartOutcome.Unknown, call(MockResponse().setResponseCode(404)))
        assertEquals(PartOutcome.Refused(413, null), call(MockResponse().setResponseCode(413)))
        assertEquals(PartOutcome.Refused(422, "size_mismatch"), call(MockResponse().setResponseCode(422).setBody("""{"error":"size_mismatch"}""")))
        assertEquals(PartOutcome.QuotaExceeded, call(MockResponse().setResponseCode(507).setBody("""{"error":"quota_exceeded"}""")))
        assertEquals(PartOutcome.RateLimited(11), call(MockResponse().setResponseCode(429).setHeader("Retry-After", "11")))
        assertEquals(PartOutcome.RetryLater(502), call(MockResponse().setResponseCode(502)))
        assertEquals(PartOutcome.Rejected(403), call(MockResponse().setResponseCode(403)))
        server.enqueue(MockResponse().setResponseCode(401)); try { api.putPart(id, 0, body(byteArrayOf(1))); fail() } catch (e: PairingInvalidException) {}
    }

    @Test fun aPartThatChangesWhileSendingIsAbandonedNotSentShort() = runTest {
        server.enqueue(MockResponse().setBody("{}"))
        val out = api.putPart(id, 0, body(ByteArray(100), size = 100) { ByteArrayInputStream(ByteArray(60)) })       // delivers 60 of the promised 100
        assertEquals(PartOutcome.RetryLater(null), out)
    }

    @Test fun badIdsNeverReachTheNetwork() = runTest {
        assertEquals(PartOutcome.Rejected(400), api.putPart("../x", 0, body(byteArrayOf(1))))
        assertEquals(PartOutcome.Rejected(400), api.putPart(id, -1, body(byteArrayOf(1))))
        assertEquals(PartOutcome.Rejected(400), api.putPartMissing("a/b", 0)); assertEquals(0, server.requestCount)
    }

    @Test fun missingIsAnEmptySignedPut() = runTest {
        server.enqueue(MockResponse().setBody("""{"stored":true}"""))
        assertEquals(PartOutcome.Stored, api.putPartMissing(id, 2))
        val r = server.takeRequest(); assertEquals("PUT", r.method); assertEquals("/api/v1/device/messages/$id/parts/2/missing", r.path); assertEquals(0, r.bodySize)
        assertTrue(signer.verify(DeviceAuthHeaders.message("PUT", r.path!!, ByteArray(0), now).toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    // ---- attachment download ----
    @Test fun downloadIsASignedGetThatReportsWhatArrived() = runTest {
        val bytes = ByteArray(50_000) { it.toByte() }
        server.enqueue(MockResponse().setBody(Buffer().write(bytes)))
        val dest = tmp.newFile()
        val out = api.downloadAttachment("job-1", "att_1", dest, 100_000)
        assertEquals(DownloadOutcome.Ok(bytes.size.toLong(), sha256(bytes)), out); assertArrayEquals(bytes, dest.readBytes())
        val r = server.takeRequest(); assertEquals("GET", r.method); assertEquals("/api/v1/device/jobs/job-1/attachments/att_1", r.path)
        assertTrue(signer.verify(DeviceAuthHeaders.message("GET", r.path!!, ByteArray(0), now).toByteArray(), r.getHeader("X-Device-Signature")!!))
    }

    @Test fun downloadStatusMappingAndTheSizeCap() = runTest {
        suspend fun call(r: MockResponse, max: Long = 1000): DownloadOutcome { server.enqueue(r); return api.downloadAttachment("j", "a", tmp.newFile(), max) }
        assertEquals(DownloadOutcome.Gone(403), call(MockResponse().setResponseCode(403).setBody("""{"error":"not_leasing_device"}""")))
        assertEquals(DownloadOutcome.Gone(410), call(MockResponse().setResponseCode(410)))
        assertEquals(DownloadOutcome.Gone(404), call(MockResponse().setResponseCode(404)))
        assertEquals(DownloadOutcome.RetryLater(503), call(MockResponse().setResponseCode(503)))
        assertEquals(DownloadOutcome.Refused(200), call(MockResponse().setBody(Buffer().write(ByteArray(2000))), max = 1000))
        assertEquals(DownloadOutcome.Refused(400), api.downloadAttachment("../j", "a", tmp.newFile(), 10))
        server.enqueue(MockResponse().setResponseCode(401)); try { api.downloadAttachment("j", "a", tmp.newFile(), 10); fail() } catch (e: PairingInvalidException) {}
    }

    // ---- manifest and report ----
    private fun signed(body: String) = MockResponse().setBody(body).setHeader("X-Manifest-Signature", TestServerKey.sign(body.toByteArray()))
    private fun manifest(extra: String) = """{"challenge":"Y2g=","job_id":"job-1","lease_expires":${now + 600},"sim_subscription_id":3,"text":"hi","to":"+61412345678"$extra}"""

    @Test fun mmsManifestCarriesTheSubjectAndAttachmentsBoundToTheirHashes() = runTest {
        server.enqueue(signed(manifest(""","kind":"mms","subject":"Trip","attachments":[{"id":"att_1","content_type":"image/jpeg","size":123,"sha256":"${"b".repeat(64)}","name":"p.jpg"}]""")))
        val j = api.pullJob()!!
        assertEquals("mms", j.kind); assertEquals("Trip", j.subject)
        assertEquals(listOf(MmsAttachmentRef("att_1", "image/jpeg", 123, "b".repeat(64), "p.jpg")), j.attachments)
    }

    @Test fun manifestWithoutKindIsAnSmsAndAnUnknownKindOrBrokenAttachmentIsDiscarded() = runTest {
        server.enqueue(signed(manifest(""))); assertEquals("sms", api.pullJob()!!.kind)
        for (extra in listOf(""","kind":"fax"""", ""","kind":"mms","attachments":[{"id":"x"}]""", ""","attachments":[{"id":"a","content_type":"x","size":1,"sha256":"s","name":"n"}]""")) {
            server.enqueue(signed(manifest(extra))); try { api.pullJob(); fail(extra) } catch (e: ManifestSignatureException) {}
        }
    }

    @Test fun reportCarriesTheMmsMessageIdOnlyWhenThereIsOne() = runTest {
        server.enqueue(MockResponse().setBody("{}")); server.enqueue(MockResponse().setBody("{}"))
        api.report("job-1", "sent", null, null, "mmsc-123"); api.report("job-1", "sent", com.a42r.smsgateway.net.Segments(1, 1, 0, 0), null)
        val a = json(server.takeRequest()); val b = json(server.takeRequest())
        assertEquals("mmsc-123", a["mms_message_id"]!!.jsonPrimitive.content); assertFalse(a.containsKey("segments")); assertFalse(b.containsKey("mms_message_id"))
    }

    // ---- heartbeat and register ----
    @Test fun heartbeatAlwaysSendsCapsAndPerSimMmsLimit() = runTest {
        server.enqueue(MockResponse().setBody("{}")); server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(HeartbeatPayload(50, "wifi", "1", true, 3600, listOf(SimInfo(1, "+614", "A", 307_200), SimInfo(2, "", null)), listOf("mms_recv", "mms_send")))
        api.heartbeat(HeartbeatPayload(50, "wifi", "1", true, 3600, null))
        val a = json(server.takeRequest()); val b = json(server.takeRequest())
        assertEquals(listOf("mms_recv", "mms_send"), a["caps"]!!.jsonArray.map { it.jsonPrimitive.content })
        val sims = a["sims"]!!.jsonArray.map { it.jsonObject }
        assertEquals("307200", sims[0]["mms_max_bytes"]!!.jsonPrimitive.content); assertFalse(sims[1].containsKey("mms_max_bytes"))
        assertEquals(0, b["caps"]!!.jsonArray.size)           // an empty list is "none", so the server can drop a capability
    }

    @Test fun registerSendsCapsAndMmsLimitToo() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"a","push_key_b64":"AAAA"}"""))
        OkHttpPairingApi(allowInsecure = true).register(server.url("").toString().trimEnd('/'),
            RegisterRequest("t", null, "f", "P", "s", "n", listOf(SimInfo(1, "+1", null, 500_000)), "m", caps = listOf("mms_recv")))
        val o = json(server.takeRequest())
        assertEquals(listOf("mms_recv"), o["caps"]!!.jsonArray.map { it.jsonPrimitive.content }); assertEquals("500000", o["sims"]!!.jsonArray.single().jsonObject["mms_max_bytes"]!!.jsonPrimitive.content)
    }
}
