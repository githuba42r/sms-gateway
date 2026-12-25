package com.a42r.smsgateway.auth

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.pairing.PairingDataWiper
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.util.Random

class AuthChoicesTest {
    @Test fun correctOnceTwoDistinctDecoysInRangeForEveryN() {
        val r = Random(1)
        for (n in 10..99) repeat(50) {
            val c = AuthChoices.make(n, r)
            assertEquals(3, c.size); assertEquals(1, c.count { it == n }); assertEquals(3, c.toSet().size)
            assertTrue(c.all { it in 10..99 }); assertTrue(AuthChoices.valid(n, c))
        }
    }

    @Test fun positionOfTheCorrectNumberIsUniform() {
        val r = Random(2)
        val pos = IntArray(3)
        repeat(30_000) { pos[AuthChoices.make(47, r).indexOf(47)]++ }
        pos.forEach { assertTrue("positions ${pos.toList()}", it in 9_400..10_600) }
    }

    @Test fun decoysAreNotBiasedTowardsNeighbours() {
        val r = Random(3)
        val seen = HashMap<Int, Int>()
        repeat(20_000) { AuthChoices.make(50, r).filter { it != 50 }.forEach { d -> seen[d] = (seen[d] ?: 0) + 1 } }
        assertEquals(89, seen.size)                                    // every other 2-digit number appears
        assertTrue(seen.values.all { it in 300..620 })                 // ~449 each
    }

    @Test fun seededRandomIsReproducible() { assertEquals(AuthChoices.make(33, Random(9)), AuthChoices.make(33, Random(9))) }

    @Test fun invalidStoredSetsAreRejected() {
        assertFalse(AuthChoices.valid(47, listOf(47, 47, 12)))
        assertFalse(AuthChoices.valid(47, listOf(12, 13, 14)))
        assertFalse(AuthChoices.valid(47, listOf(47, 9, 12)))
        assertFalse(AuthChoices.valid(47, listOf(47, 12)))
    }
}

class AuthRequestStoreTest {
    private val clock = Clock()
    private val kv = MemoryKv()
    private val store = AuthRequestStore(kv, { clock.now() }, Random(5))

    @Test fun acceptGetAndPending() {
        assertNotNull(store.accept(ring()))
        assertEquals(47, store.get(RID)!!.n)
        assertEquals(listOf(RID), store.pending().map { it.rid })
    }

    @Test fun choicesSurviveARecreatedStore() {
        val first = store.accept(ring())!!.choices
        val again = AuthRequestStore(kv, { clock.now() }, Random(999))      // process death: new instance, other randomness
        assertEquals(first, again.get(RID)!!.choices)
        assertEquals(first, again.accept(ring())!!.choices)                // a resend keeps them too
    }

    @Test fun ledgerBlocksReplayAfterDecisionAndAfterResolved() {
        store.accept(ring()); store.markDone(RID)
        assertNull(store.get(RID)); assertTrue(store.isSpent(RID, ST)); assertFalse(store.isResolvedElsewhere(RID))
        assertNull(store.accept(ring()))
        store.markDone("rq_Other0000000000000000", elsewhere = true)
        assertTrue(store.isResolvedElsewhere("rq_Other0000000000000000"))
        assertNull(store.accept(ring(rid = "rq_Other0000000000000000", st = "Other_state_0000000000000000")))
    }

    @Test fun ringsArePurgedAfterExpPlus60AndPendingHidesExpired() {
        store.accept(ring())
        clock.s = NOW + 121; assertTrue(store.pending().isEmpty()); assertNotNull(store.get(RID))
        clock.s = NOW + 120 + 61; store.purge(); assertNull(store.get(RID))
        assertTrue(kv.keys().none { it.startsWith("auth.ring.") })
    }

    @Test fun ledgerEntriesExpireLater() {
        store.accept(ring()); store.markDone(RID)
        clock.s = NOW + 120 + AuthRequestStore.LEDGER_KEEP_S + 1; store.purge()
        assertFalse(store.isSpent(RID, ST))
    }

    @Test fun ledgerStoresOnlyAHashOfTheState() {
        store.accept(ring()); store.markDone(RID)
        assertTrue(kv.keys().none { ST in it }); assertTrue(kv.keys().mapNotNull { kv.get(it) }.none { ST in it })
    }

    @Test fun clearForgetsEverything() {
        store.accept(ring()); store.markDone(RID); store.accept(ring(rid = "rq_Second000000000000000", st = "Second_state_000000000000000"))
        store.clear()
        assertTrue(kv.keys().none { it.startsWith("auth.") })
        assertFalse(store.isSpent(RID, ST))
    }

    @Test fun changesTick() {
        val before = store.changes.value
        store.accept(ring()); assertTrue(store.changes.value > before)
    }

    @Test fun pairingWiperClearsTheAuthStoreAndNotifications() = runTest {
        val notifier = FakeNotifier()
        val inbox = AuthInbox(store, notifier, { true }, { AID })
        store.accept(ring())
        PairingDataWiper(null, {}, {}, null, { inbox.forget() }).forget()
        assertNull(store.get(RID)); assertEquals(1, notifier.cancelledAll)
    }
}

class AuthDecisionBodyTest {
    @Test fun approveBodyIsSortedCompactJson() {
        val b = String(AuthDecisionBody.json(ring(), AuthChoice.Approve(47, uv = true), NOW + 15))
        assertEquals("""{"account_id":"$AID","chosen_number":47,"decided_ts":${NOW + 15},"decision":"approve","mobile":"+61412345678","state":"$ST","uv":true}""", b)
    }

    @Test fun denyBodyHasNullNumberUvFalseAndReason() {
        val b = String(AuthDecisionBody.json(ring(m = null), AuthChoice.Deny(AuthChoice.DECLINED), NOW))
        assertEquals("""{"account_id":"$AID","chosen_number":null,"decided_ts":$NOW,"decision":"deny","mobile":null,"reason":"declined","state":"$ST","uv":false}""", b)
    }

    @Test fun signedStringIsTheStandardDeviceFormat() {
        val body = AuthDecisionBody.json(ring(), AuthChoice.Approve(47, false), NOW)
        assertEquals("POST|/api/v1/device/auth/$RID/decision|${DeviceAuthHeaders.sha256Hex(body)}|$NOW", AuthDecisionBody.signedString(RID, body, NOW))
    }

    @Test(expected = IllegalArgumentException::class) fun pathRejectsAForeignRid() { AuthDecisionBody.path("../x") }

    /** Contract vector: body, sha256, signed string byte-for-byte, and the fixed P-256 signature verifies over it. */
    @Test fun vectorsMatchByteForByte() {
        val v = PhoneAuthVectors.load()
        val pt = kotlinx.serialization.json.Json.parseToJsonElement(v.authPlaintext) as kotlinx.serialization.json.JsonObject
        val parsed = AuthRingParser.fromPush(pt, v.now, (pt["aid"] as kotlinx.serialization.json.JsonPrimitive).content) as AuthParse.Ok
        val r = parsed.ring
        assertEquals(v.decisionRid, r.rid)
        assertEquals(v.decisionPath, AuthDecisionBody.path(r.rid))
        val body = AuthDecisionBody.json(r, AuthChoice.Approve(r.n, uv = true), v.decidedTs)
        assertEquals(v.decisionBody, String(body))
        assertEquals(v.decisionSha, DeviceAuthHeaders.sha256Hex(body))
        assertEquals(v.signedString, AuthDecisionBody.signedString(r.rid, body, v.decisionTs))
        assertEquals(v.denyNotMeBody, String(AuthDecisionBody.json(r, AuthChoice.Deny(AuthChoice.NOT_ME), v.decidedTs)))
        val der = Base64.getMimeDecoder().decode(v.publicKeyPem.lines().filter { !it.startsWith("-----") }.joinToString(""))
        val pub = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(der))
        assertTrue(Signature.getInstance("SHA256withECDSA").apply { initVerify(pub); update(v.signedString.toByteArray()) }.verify(Base64.getDecoder().decode(v.signatureB64)))
    }
}

class AuthNotificationPolicyTest {
    private val rec = StoredAuth(RID, NOW, AID, 47, ST, NOW + 120, "+61412345678", listOf(12, 47, 80))

    @Test fun specIsRedactedTaggedTimedAndDenyOnly() {
        val s = AuthNotificationPolicy.spec(rec, "sms.example.com", NOW * 1000 + 20_000, "Sign-in request") { "Tap to review a sign-in to $it" }!!
        assertEquals("signin_requests", s.channelId)
        assertEquals(RID, s.tag)
        assertEquals("Sign-in request", s.title)
        assertEquals("Sign-in request", s.publicTitle)
        assertEquals("Tap to review a sign-in to sms.example.com", s.text)
        assertEquals(100_000L, s.timeoutMs)
        assertEquals(listOf(AuthNotificationSpec.Action.Deny), s.actions)
        assertTrue(s.visibilityPrivate); assertTrue(s.highPriority)
        for (secret in listOf("47", ST, "+61412345678", "412345678", AID, "678")) {
            assertFalse("leaks $secret", s.title.contains(secret) || s.text.contains(secret) || s.publicTitle.contains(secret))
        }
    }

    @Test fun expiredGivesNothing() { assertNull(AuthNotificationPolicy.spec(rec, "h", (NOW + 120) * 1000, "t") { it }) }

    @Test fun hostIsTakenFromTheServerUrlOnly() {
        assertEquals("sms.example.com", AuthNotificationPolicy.host("https://sms.example.com/x?y=1"))
        assertNull(AuthNotificationPolicy.host("not a url")); assertNull(AuthNotificationPolicy.host(null))
    }

    @Test fun mobileMaskShowsCountryAndLastThreeOnly() {
        assertEquals("+61••••••678", AuthMask.mobile("+61412345678"))
        assertNull(AuthMask.mobile(null))
    }
}

class PhoneAuthSettingsTest {
    @Test fun bothDefaultOn() {
        val s = PhoneAuthSettings(MemoryKv())
        assertTrue(s.approveEnabled); assertTrue(s.requireFingerprint)
    }

    @Test fun capAdvertisedOnlyWhileApproveIsOnAndChangeSendsAHeartbeat() {
        var beats = 0
        val s = PhoneAuthSettings(MemoryKv()) { beats++ }
        assertEquals(listOf("phone_auth"), PhoneAuthCaps.compute(s.approveEnabled))
        s.approveEnabled = false
        assertEquals(emptyList<String>(), PhoneAuthCaps.compute(s.approveEnabled)); assertEquals(1, beats)
        s.approveEnabled = false; assertEquals(1, beats)                 // no change, no heartbeat
        s.approveEnabled = true; assertEquals(2, beats)
    }

    @Test fun settingsPersist() {
        val kv = MemoryKv()
        PhoneAuthSettings(kv).apply { approveEnabled = false; requireFingerprint = false }
        PhoneAuthSettings(kv).let { assertFalse(it.approveEnabled); assertFalse(it.requireFingerprint) }
    }

    @Test fun biometricGate() {
        assertEquals(BiometricGate.Prompt, BiometricGate.decide(requireFingerprint = true, deviceSecure = true))
        assertEquals(BiometricGate.NoScreenLock, BiometricGate.decide(requireFingerprint = true, deviceSecure = false))
        assertEquals(BiometricGate.SendWithoutPrompt, BiometricGate.decide(requireFingerprint = false, deviceSecure = true))
        assertEquals(BiometricGate.SendWithoutPrompt, BiometricGate.decide(requireFingerprint = false, deviceSecure = false))
    }

    @Test fun turningFingerprintOffNeedsOneUnlockWhenThePhoneIsSecure() {
        assertEquals(FingerprintSettingPolicy.VerifyFirst, FingerprintSettingPolicy.onToggle(newValue = false, deviceSecure = true))
        assertEquals(FingerprintSettingPolicy.Apply, FingerprintSettingPolicy.onToggle(newValue = false, deviceSecure = false))
        assertEquals(FingerprintSettingPolicy.Apply, FingerprintSettingPolicy.onToggle(newValue = true, deviceSecure = true))
    }
}
