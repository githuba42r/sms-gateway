package com.a42r.smsgateway.notice

import com.a42r.smsgateway.DoorbellSealer
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.doorbell.DoorbellActions
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.doorbell.DoorbellResult
import com.a42r.smsgateway.doorbell.WorkDoorbellActions
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

/** Task 74b: the `notice` doorbell (kind number_conflict), the banner store and the inbox. */
class AccountNoticeTest {
    private val key = ByteArray(32) { (it * 7).toByte() }
    private val store = FakeStore().apply {
        current = Pairing("dev", "auth", Base64.getEncoder().encodeToString(key), "https://sms.example.com", "PEM", null)
    }
    private val state = GatewayState(memKv()) { 1_000_000L }
    private val got = mutableListOf<Notice>()
    private val actions = object : DoorbellActions {
        override fun enqueueSend() {}; override fun requestSync() {}; override fun requestPing() {}; override fun requestContacts() {}
        override fun unpair(deviceId: String) {}
        override fun notice(n: Notice) { got += n }
    }
    private val p = DoorbellProcessor(store, state, actions)

    private fun notice(pushId: String = "notice-" + "a".repeat(32), extra: String = "\"kind\":\"number_conflict\",\"ts\":1767225600") =
        p.process(DoorbellSealer.doorbell(key, """{"challenge_key":"ck",$extra,"push_id":"$pushId","server_url":"https://sms.example.com","type":"notice","v":1}"""))

    @Test fun aValidNoticeIsDispatchedOnceAndDeduplicated() {
        assertEquals(DoorbellResult.Accepted("notice"), notice())
        assertEquals(listOf(Notice("number_conflict", 1767225600L)), got)
        assertEquals(DoorbellResult.Ignored("duplicate"), notice())
        assertEquals(1, got.size)
    }

    @Test fun badPushIdKindOrTimeIsDroppedUnseen() {
        assertEquals(DoorbellResult.Ignored("bad_notice"), notice(pushId = "j1"))                                 // a job id: never a notice
        assertEquals(DoorbellResult.Ignored("bad_notice"), notice(pushId = "notice-b", extra = "\"kind\":\"other\",\"ts\":5"))
        assertEquals(DoorbellResult.Ignored("bad_notice"), notice(pushId = "notice-c", extra = "\"kind\":\"number_conflict\",\"ts\":\"5\""))
        assertEquals(DoorbellResult.Ignored("bad_notice"), notice(pushId = "notice-d", extra = "\"kind\":\"number_conflict\""))
        assertEquals(DoorbellResult.Ignored("bad_notice"), notice(pushId = "notice-e", extra = "\"kind\":5,\"ts\":5"))
        assertEquals(emptyList<Notice>(), got)
    }

    @Test fun anotherServersNoticeIsDropped() {
        val r = p.process(DoorbellSealer.doorbell(key, """{"challenge_key":"ck","kind":"number_conflict","ts":5,"push_id":"notice-x","server_url":"https://evil.example.com","type":"notice","v":1}"""))
        assertEquals(DoorbellResult.Ignored("wrong_server"), r)
    }

    @Test fun theSharedNoticeVectorFromTheServerOpensAndDispatches() {
        val f = java.io.File("../../docs/test-vectors-notice.json").takeIf { it.exists() } ?: java.io.File("docs/test-vectors-notice.json")
        val v = (Json.parseToJsonElement(f.readText()).jsonObject["doorbell"] as JsonArray).single() as JsonObject
        fun str(o: JsonObject, k: String) = (o[k] as JsonPrimitive).content
        assertTrue(str(v, "push_id").startsWith(AccountNotice.PUSH_PREFIX))
        store.current = Pairing("devN", "auth", str(v, "push_key_b64"), "https://sms.example.com", "PEM", null)
        val exp = v["expected"] as JsonObject
        assertEquals(DoorbellResult.Accepted("notice"), p.process(mapOf("p" to str(exp, "p"), "i" to str(exp, "i"))))
        val payload = v["payload"] as JsonObject
        assertEquals(listOf(Notice(str(payload, "kind"), str(payload, "ts").toLong())), got)
        // server/smsgw/numberconflict.py rings with f"notice-{uuid.uuid4().hex}"
        val src = java.io.File("../../server/smsgw/numberconflict.py").takeIf { it.exists() } ?: java.io.File("server/smsgw/numberconflict.py")
        if (src.exists()) assertTrue(src.readText().contains("\"notice\", f\"${AccountNotice.PUSH_PREFIX}"))
    }

    @Test fun workActionsRouteNotices() {
        val seen = mutableListOf<Notice>()
        WorkDoorbellActions(send = {}, sync = {}, heartbeatNow = {}, noticeNow = { seen += it }).notice(Notice("number_conflict", 9))
        assertEquals(listOf(Notice("number_conflict", 9)), seen)
    }

    @Test fun storeShowsTheBannerUntilDismissedAndAgainForANewerNotice() {
        val kv = MemoryKv()
        val s = NoticeStore(kv)
        assertNull(s.banner.value)
        assertTrue(s.record(100)); assertEquals(100L, s.banner.value)
        assertFalse(s.record(100)); assertFalse(s.record(50))                              // repeats and older ones are not new
        s.dismiss(); assertNull(s.banner.value)
        assertNull(NoticeStore(kv).banner.value)                                          // dismissal survives a restart
        assertTrue(s.record(200)); assertEquals(200L, NoticeStore(kv).banner.value)
        s.forget(); assertNull(s.banner.value); assertNull(NoticeStore(kv).banner.value)
        assertTrue(s.record(10))                                                          // after a re-pair anything is new again
    }

    @Test fun inboxStoresFirstNotifiesOncePerNewNoticeAndSurvivesANotifierFailure() {
        val shown = mutableListOf<Notice>()
        val s = NoticeStore(MemoryKv())
        val inbox = NoticeInbox(s, NoticeNotifier { shown += it })
        assertTrue(inbox.onNotice(Notice("number_conflict", 5)))
        assertTrue(inbox.onNotice(Notice("number_conflict", 5)))
        assertEquals(1, shown.size); assertEquals(5L, s.banner.value)
        // no POST_NOTIFICATIONS / the notifier throws: the banner still shows
        val s2 = NoticeStore(MemoryKv())
        assertTrue(NoticeInbox(s2, NoticeNotifier { throw SecurityException("no permission") }).onNotice(Notice("number_conflict", 7)))
        assertEquals(7L, s2.banner.value)
        inbox.forget(); assertNull(s.banner.value)
    }

    @Test fun hostIsTheServerHostOrNull() {
        assertEquals("sms.example.com", AccountNotice.host("https://sms.example.com/x"))
        assertNull(AccountNotice.host(null)); assertNull(AccountNotice.host("not a url"))
    }
}
