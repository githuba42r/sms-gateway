package com.a42r.smsgateway.mms

import com.a42r.smsgateway.JcaTestSigner
import com.a42r.smsgateway.TestServerKey
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.heartbeat.HeartbeatPayload
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.net.OkHttpGatewayApi
import com.a42r.smsgateway.pairing.FakeStore
import com.a42r.smsgateway.pairing.OkHttpPairingApi
import com.a42r.smsgateway.pairing.RegisterRequest
import com.a42r.smsgateway.pairing.SimInfo
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayInputStream
import java.security.MessageDigest

/**
 * The phone half of the MMS wire contract (docs/test-vectors-mms.json `contract`). The server's tests/mms/test_android_contract.py
 * replays the very same request bodies against the real server and asserts the very same responses, so a change on either side
 * that breaks the other fails one of the two suites.
 */
class MmsContractTest {
    private val c: JsonObject = MmsVectors.root["contract"]!!.jsonObject
    private val server = MockWebServer()
    private val signer = JcaTestSigner()
    private val store = FakeStore()
    private val now = 1_800_000_000L
    private lateinit var api: OkHttpGatewayApi

    @Before fun up() {
        server.start()
        store.current = Pairing("dev", "smsgwd_secret", "k", server.url("/").toString().trimEnd('/'), TestServerKey.publicPem, null)
        api = OkHttpGatewayApi(store, signer, GatewayState(memKv()) { 0L }, now = { now }, allowInsecure = true, elapsedMs = { 5_000L })
    }
    @After fun down() { server.shutdown() }

    private fun obj(vararg path: String): JsonObject = path.fold(c) { o, k -> o[k]!!.jsonObject }
    private fun body(r: okhttp3.mockwebserver.RecordedRequest): JsonElement = Json.parseToJsonElement(r.body.readUtf8())
    private fun sha(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }

    @Test fun constantsAgreeWithTheServer() {
        val k = obj("constants")
        fun n(key: String) = k[key]!!.jsonPrimitive.long
        assertEquals(n("fallback_limit_bytes"), MmsLimits.FALLBACK_BYTES.toLong())
        assertEquals(n("pdu_overhead_bytes"), MmsSendRunner.OVERHEAD_BYTES)
        assertEquals(n("max_part_bytes"), MmsInboundLimits.MAX_PART_BYTES)
        assertEquals(n("max_message_bytes"), MmsInboundLimits.MAX_MESSAGE_BYTES)
        assertEquals(n("max_parts"), MmsInboundLimits.MAX_PARTS.toLong())
        assertEquals(n("thumb_max_bytes"), ThumbnailMaker.MAX_BYTES.toLong())
    }

    @Test fun heartbeatBodies() = runTest {
        server.enqueue(MockResponse().setBody("{}")); server.enqueue(MockResponse().setBody("{}"))
        api.heartbeat(HeartbeatPayload(50, "wifi", "1.2.3", true, 3600,
            listOf(SimInfo(1, "+61400000009", "SIM 1", 307_200), SimInfo(2, "", null)), listOf(MmsCaps.RECV, MmsCaps.SEND)))
        api.heartbeat(HeartbeatPayload(null, "wifi", "1.2.3", false, 3600, null, MmsCaps.compute(readSms = false, sendSms = false, sendBeta = true)))
        assertEquals(obj("heartbeat")["body"], body(server.takeRequest()))
        assertEquals(obj("heartbeat")["body_no_caps_granted"], body(server.takeRequest()))
    }

    @Test fun registerCarriesCapsAndTheSimLimit() = runTest {
        server.enqueue(MockResponse().setResponseCode(201).setBody("""{"device_id":"d","device_auth":"a","push_key_b64":"AAAA"}"""))
        OkHttpPairingApi(allowInsecure = true).register(server.url("").toString().trimEnd('/'),
            RegisterRequest("t", null, "f", "P", "s", "n", listOf(SimInfo(1, "+61400000009", null, 500_000)), "m", caps = listOf(MmsCaps.RECV)))
        val o = body(server.takeRequest()).jsonObject
        assertEquals(obj("register")["caps"], o["caps"]); assertEquals(obj("register")["sims"], o["sims"])
    }

    @Test fun metadataBatchAndTheAckWithPartsNeeded() = runTest {
        val up = obj("mms_upload")
        val msgs = up["body"]!!.jsonObject["messages"]!!.jsonArray.map { it.jsonObject }
        val kIn = msgs[0]["device_msg_id"]!!.jsonPrimitive.content; val kOut = msgs[1]["device_msg_id"]!!.jsonPrimitive.content
        assertEquals(MmsKey.of("in", "<ABC123@mmsc.example>", 17, 1_700_000_000), kIn)
        assertEquals(MmsKey.of("out", "<ABC123@mmsc.example>", 18, 1_700_000_000), kOut)
        fun size(i: Int, o: Int) = msgs[i]["parts"]!!.jsonArray[o].jsonObject["size"]!!.jsonPrimitive.long
        val items = listOf(
            MmsUploadItem(kIn, "in", "+61412345678", "Here it is", 1, 1_766_657_700_000L, "The spot", listOf("+61433333333"), "<ABC123@mmsc.example>",
                listOf(MmsPartDecl(0, "image/jpeg", size(0, 0), "IMG_1.jpg", "content", null), MmsPartDecl(1, "text/x-vcard", size(0, 1), "Ann Lee.vcf", "content", null),
                    MmsPartDecl(2, "image/jpeg", size(0, 2), null, "thumb", 0))),
            MmsUploadItem(kOut, "out", "+61412345678", "", null, 1_766_657_701_000L, null, emptyList(), "<ABC123@mmsc.example>", emptyList()))
        server.enqueue(MockResponse().setBody(up["response"].toString()))
        val out = api.uploadMms(items)
        assertEquals(up["body"], body(server.takeRequest()))
        assertEquals(MmsMetaOutcome.Ok(listOf(kIn, kOut), mapOf(kIn to listOf(0, 1, 2), kOut to emptyList())), out)
        server.enqueue(MockResponse().setBody(up["response_again"].toString()))
        assertEquals(MmsMetaOutcome.Ok(listOf(kIn, kOut), mapOf(kIn to listOf(0, 1, 2), kOut to emptyList())), api.uploadMms(items))
    }

    @Test fun partPutMissingAndStatusCodes() = runTest {
        val pp = obj("part_put")
        val bytes = pp["body_hex"]!!.jsonPrimitive.content.hexBytes()
        val key = pp["device_msg_id"]!!.jsonPrimitive.content; val ord = pp["ordinal"]!!.jsonPrimitive.content.toInt()
        val part = object : PartBody { override val size = bytes.size.toLong(); override val sha256Hex = sha(bytes); override fun open() = ByteArrayInputStream(bytes) }
        assertEquals(pp["sha256"]!!.jsonPrimitive.content, part.sha256Hex)
        server.enqueue(MockResponse().setBody(pp["response"].toString())); server.enqueue(MockResponse().setBody(pp["response_again"].toString()))
        assertEquals(PartOutcome.Stored, api.putPart(key, ord, part)); assertEquals(PartOutcome.Stored, api.putPart(key, ord, part))
        val r = server.takeRequest(); server.takeRequest()
        assertEquals("PUT", r.method); assertEquals(pp["path"]!!.jsonPrimitive.content, r.path); assertArrayEquals(bytes, r.body.readByteArray())
        assertEquals("application/octet-stream", r.getHeader("Content-Type"))
        assertTrue(signer.verify("PUT|${pp["path"]!!.jsonPrimitive.content}|${sha(bytes)}|$now".toByteArray(), r.getHeader("X-Device-Signature")!!))

        val pm = obj("part_missing")
        server.enqueue(MockResponse().setBody(pm["response"].toString()))
        assertEquals(PartOutcome.Stored, api.putPartMissing(pm["device_msg_id"]!!.jsonPrimitive.content, pm["ordinal"]!!.jsonPrimitive.content.toInt()))
        val m = server.takeRequest()
        assertEquals(pm["path"]!!.jsonPrimitive.content, m.path); assertEquals(0L, m.bodySize)
        assertTrue(signer.verify(DeviceAuthHeaders.message("PUT", m.path!!, ByteArray(0), now).toByteArray(), m.getHeader("X-Device-Signature")!!))

        val st = obj("part_status")
        suspend fun code(k: String): PartOutcome { server.enqueue(MockResponse().setResponseCode(st[k]!!.jsonPrimitive.content.toInt()).setBody("""{"error":"$k"}""")); return api.putPart(key, ord, part) }
        assertEquals(PartOutcome.Deleted, code("deleted"))
        assertEquals(PartOutcome.Unknown, code("unknown_message"))
        assertEquals(PartOutcome.Refused(422, "size_mismatch"), code("size_mismatch"))
        assertEquals(PartOutcome.QuotaExceeded, code("quota_exceeded"))
    }

    @Test fun theServersManifestShapeParses() = runTest {
        val ex = obj("manifest", "example")
        val raw = ex.toString()
        server.enqueue(MockResponse().setBody(raw).setHeader("X-Manifest-Signature", TestServerKey.sign(raw.toByteArray())))
        val j = api.pullJob()!!
        val a = ex["attachments"]!!.jsonArray.single().jsonObject
        assertEquals("mms", j.kind); assertNull(j.subject); assertEquals("", j.text); assertEquals(ex["job_id"]!!.jsonPrimitive.content, j.jobId)
        assertEquals(listOf(MmsAttachmentRef(a["id"]!!.jsonPrimitive.content, "image/jpeg", a["size"]!!.jsonPrimitive.long, a["sha256"]!!.jsonPrimitive.content, "beach.jpg")), j.attachments)
    }

    @Test fun reportBodies() = runTest {
        val rep = obj("report")
        val reasons = rep["failed_reasons"]!!.jsonArray.map { it.jsonPrimitive.content }
        repeat(reasons.size + 1) { server.enqueue(MockResponse().setBody("{}")) }
        api.report("job-1", "sent", null, null, "<sent1@mmsc.example>")
        assertEquals(rep["sent"], body(server.takeRequest()))
        for (r in reasons) {
            api.report("job-1", "failed", null, r)
            assertEquals(Json.parseToJsonElement("""{"state":"failed","reason":"$r"}"""), body(server.takeRequest()))
        }
        assertTrue(MmsResultCodes.reason(77) in reasons && MmsResultCodes.reason(11) in reasons && MmsResultCodes.reason(1) in reasons)
    }
}
