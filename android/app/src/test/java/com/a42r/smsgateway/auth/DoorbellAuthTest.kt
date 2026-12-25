package com.a42r.smsgateway.auth

import com.a42r.smsgateway.DoorbellSealer
import com.a42r.smsgateway.crypto.DoorbellCrypto
import com.a42r.smsgateway.data.AccountInfo
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.doorbell.DoorbellActions
import com.a42r.smsgateway.doorbell.DoorbellProcessor
import com.a42r.smsgateway.doorbell.DoorbellResult
import com.a42r.smsgateway.memKv
import com.a42r.smsgateway.pairing.FakeStore
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

/** §5.3 DoorbellProcessorTest part for `auth` / `auth_resolved`, plus the contract vector for the sealed doorbells. */
class DoorbellAuthTest {
    private val key = ByteArray(32) { (it * 5 + 3).toByte() }
    private val store = FakeStore().apply {
        current = Pairing("dev", "auth", Base64.getEncoder().encodeToString(key), "https://sms.example.com", "PEM", null,
            account = AccountInfo(AID, "a@example.com", "alice"), accountAtMs = 1L)
    }
    private val state = GatewayState(memKv()) { 1_000L }
    private val clock = Clock()
    private val authStore = authStore(clock)
    private val notifier = FakeNotifier()
    private var enabled = true
    private val inbox = AuthInbox(authStore, notifier, { enabled }, { store.current?.account?.accountId })
    private val calls = mutableListOf<String>()
    private val actions = object : DoorbellActions {
        override fun enqueueSend() { calls += "send" }
        override fun requestSync() { calls += "sync" }
        override fun requestPing() { calls += "ping" }
        override fun requestContacts() { calls += "contacts" }
        override fun unpair(deviceId: String) { calls += "unpair" }
        override fun requestAuth(ring: AuthRing): Boolean { calls += "auth:${ring.rid}"; return inbox.onRing(ring) }
        override fun resolveAuth(rid: String) { calls += "resolved:$rid"; inbox.onResolved(rid) }
    }
    private val p = DoorbellProcessor(store, state, actions, inbox) { clock.now() }

    private fun bell(json: String) = p.process(DoorbellSealer.doorbell(key, json))
    private fun resolvedJson(pushId: String = "pa_res_1", rid: String = "\"$RID\"") =
        """{"challenge_key":"ck","push_id":"$pushId","rid":$rid,"server_url":"https://sms.example.com","type":"auth_resolved","v":1}"""

    @Test fun authAcceptedStoresAndNotifies() {
        assertEquals(DoorbellResult.Accepted("auth"), bell(authJson()))
        assertEquals(listOf("auth:$RID"), calls)
        assertEquals(listOf(RID), notifier.shown)
        val rec = authStore.get(RID)!!
        assertEquals(47, rec.n); assertEquals(ST, rec.st); assertEquals("+61412345678", rec.m)
    }

    @Test fun eachMalformedFieldIsDroppedAsBadAuth() {
        val bad = listOf(
            "rid" to "\"short\"", "rid" to "\"$RID!\"", "rid" to "<absent>", "rid" to "123",
            "st" to "\"tooShort\"", "st" to "\"${"a".repeat(44)}\"", "st" to "<absent>",
            "n" to "9", "n" to "100", "n" to "\"47\"", "n" to "47.5", "n" to "<absent>", "n" to "true",
            "exp" to "\"${NOW + 120}\"", "exp" to "<absent>",
            "ts" to "0", "ts" to "${NOW + 500}", "ts" to "\"$NOW\"",
            "aid" to "\"\"", "aid" to "7", "aid" to "<absent>",
            "m" to "\"0412345678\"", "m" to "\"+61 412\"", "m" to "5",
        )
        bad.forEachIndexed { i, (k, v) ->
            assertEquals("$k=$v", DoorbellResult.Ignored("bad_auth"), bell(authJson(pushId = "pa_bad_$i", extra = mapOf(k to v))))
        }
        assertEquals(bad.size, state.counter("doorbell_bad_auth"))
        assertTrue(calls.isEmpty()); assertTrue(notifier.shown.isEmpty())
    }

    @Test fun nullMobileIsAccepted() {
        assertEquals(DoorbellResult.Accepted("auth"), bell(authJson(extra = mapOf("m" to "null"))))
        assertEquals(null, authStore.get(RID)!!.m)
    }

    @Test fun foreignAccountIsDropped() {
        assertEquals(DoorbellResult.Ignored("bad_auth"), bell(authJson(extra = mapOf("aid" to "\"acct_other\""))))
        assertEquals(1, state.counter("auth_foreign_account"))
    }

    @Test fun unknownPairedAccountIsDropped() {
        store.current = store.current!!.copy(account = null, accountAtMs = null)
        assertEquals(DoorbellResult.Ignored("bad_auth"), bell(authJson()))
        assertEquals(1, state.counter("auth_account_unknown"))
    }

    @Test fun expiredOrTooFarExpiryIsDropped() {
        assertEquals(DoorbellResult.Ignored("bad_auth"), bell(authJson("a", mapOf("exp" to "$NOW"))))
        assertEquals(DoorbellResult.Ignored("bad_auth"), bell(authJson("b", mapOf("exp" to "${NOW + 301}"))))
        assertEquals(DoorbellResult.Accepted("auth"), bell(authJson("c", mapOf("exp" to "${NOW + 300}"))))
        assertEquals(1, state.counter("auth_expired")); assertEquals(1, state.counter("auth_exp_too_far"))
    }

    @Test fun replayedPushIdIsDropped() {
        bell(authJson("same")); assertEquals(DoorbellResult.Ignored("duplicate"), bell(authJson("same")))
        assertEquals(1, notifier.shown.size)
    }

    @Test fun resendWithNewPushIdKeepsTheSameNumbersAndDecidedStateIsDropped() {
        bell(authJson("r1")); val first = authStore.get(RID)!!.choices
        assertEquals(DoorbellResult.Accepted("auth"), bell(authJson("r2")))
        assertEquals(first, authStore.get(RID)!!.choices)
        inbox.onDone(RID)                                                // this phone decided it
        assertEquals(DoorbellResult.Ignored("auth_decided"), bell(authJson("r3")))
        // even under another rid, a decided st never shows again
        assertEquals(DoorbellResult.Ignored("auth_decided"), bell(authJson("r4", mapOf("rid" to "\"rq_Zzzzzzzzzzzzzzzzzzzz\""))))
    }

    @Test fun aRingThatCouldNotBeStoredCountsAsStoreUnavailableNotDecided() {
        val failing = object : DoorbellActions by actions { override fun requestAuth(ring: AuthRing) = false }
        val q = DoorbellProcessor(store, state, failing, inbox) { clock.now() }
        assertEquals(DoorbellResult.Ignored("auth_store_unavailable"), q.process(DoorbellSealer.doorbell(key, authJson())))
        assertEquals(1, state.counter("doorbell_auth_store_unavailable"))
        assertEquals(0, state.counter("doorbell_auth_decided"))
    }

    @Test fun authDroppedWhileApproveSettingIsOff() {
        enabled = false
        assertEquals(DoorbellResult.Ignored("auth_disabled"), bell(authJson()))
        assertTrue(notifier.shown.isEmpty())
    }

    @Test fun authResolvedCancelsTheNotificationAndBlocksALateRing() {
        bell(authJson("r1"))
        assertEquals(DoorbellResult.Accepted("auth_resolved"), bell(resolvedJson()))
        assertEquals(listOf(RID), notifier.cancelled)
        assertEquals(null, authStore.get(RID))
        assertTrue(authStore.isResolvedElsewhere(RID))
        assertEquals(DoorbellResult.Ignored("auth_decided"), bell(authJson("r2")))
    }

    @Test fun authResolvedIsHonouredEvenWhenTheSettingIsOffAndBadRidDropped() {
        enabled = false
        assertEquals(DoorbellResult.Accepted("auth_resolved"), bell(resolvedJson()))
        assertEquals(DoorbellResult.Ignored("bad_auth"), bell(resolvedJson("pa_res_2", "\"x\"")))
    }

    @Test fun oldTypesUnchanged() {
        assertEquals(DoorbellResult.Accepted("send"), bell(DoorbellSealer.json("send", "j1")))
        assertEquals(DoorbellResult.Ignored("unknown_type"), bell(DoorbellSealer.json("auth_unknown", "j2")))
        assertEquals(listOf("send"), calls)
    }

    @Test fun defaultProcessorWithoutPolicyDropsAuth() {
        val plain = DoorbellProcessor(store, state, actions)
        assertEquals(DoorbellResult.Ignored("auth_disabled"), plain.process(DoorbellSealer.doorbell(key, authJson("z"))))
    }

    /** Contract vector: the sealed `auth` and `auth_resolved` doorbells open to the documented plaintext. */
    @Test fun vectorsOpen() {
        val v = PhoneAuthVectors.load()
        val k = Base64.getDecoder().decode(v.pushKeyB64)
        val (bell, fields) = DoorbellCrypto.openWithFields(k, v.authP, v.authI)
        assertEquals("auth", bell.type)
        assertEquals(Json.parseToJsonElement(v.authPlaintext).jsonObject, fields)
        val parsed = AuthRingParser.fromPush(fields, v.now, fields["aid"]!!.let { (it as kotlinx.serialization.json.JsonPrimitive).content })
        assertTrue(parsed.toString(), parsed is AuthParse.Ok)
        val (rb, rf) = DoorbellCrypto.openWithFields(k, v.resolvedP, v.resolvedI)
        assertEquals("auth_resolved", rb.type)
        assertEquals(Json.parseToJsonElement(v.resolvedPlaintext).jsonObject, rf)
        assertEquals((parsed as AuthParse.Ok).ring.rid, AuthRingParser.resolvedRid(rf))
    }

    @Test fun vectorThroughTheProcessor() {
        val v = PhoneAuthVectors.load()
        val k = Base64.getDecoder().decode(v.pushKeyB64)
        val fields = DoorbellCrypto.openWithFields(k, v.authP, v.authI).second
        val aid = (fields["aid"] as kotlinx.serialization.json.JsonPrimitive).content
        val s = FakeStore().apply { current = Pairing("dev", "auth", v.pushKeyB64, "https://sms.example.com", "PEM", null, account = AccountInfo(aid, null, null), accountAtMs = 1) }
        val c = Clock(v.now)
        val ib = AuthInbox(authStore(c), FakeNotifier(), { true }, { aid })
        val proc = DoorbellProcessor(s, GatewayState(memKv()), object : DoorbellActions {
            override fun enqueueSend() {}; override fun requestSync() {}; override fun requestPing() {}; override fun requestContacts() {}
            override fun unpair(deviceId: String) {}
            override fun requestAuth(ring: AuthRing) = ib.onRing(ring)
        }, ib) { c.now() }
        assertEquals(DoorbellResult.Accepted("auth"), proc.process(mapOf("p" to v.authP, "i" to v.authI)))
        assertFalse(ib.isSpent((fields["rid"] as kotlinx.serialization.json.JsonPrimitive).content, (fields["st"] as kotlinx.serialization.json.JsonPrimitive).content))
    }
}
