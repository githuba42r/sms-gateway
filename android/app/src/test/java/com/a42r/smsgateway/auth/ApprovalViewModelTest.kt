package com.a42r.smsgateway.auth

import com.a42r.smsgateway.net.DeviceRemovedException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ApprovalViewModelTest {
    private val api = FakeAuthApi()
    private val notifier = FakeNotifier()
    private var fingerprint = true
    private var secure = true

    private inner class Env(val scope: TestScope) {
        val clock = { NOW + scope.testScheduler.currentTime / 1000 }
        val store = AuthRequestStore(com.a42r.smsgateway.data.MemoryKv(), clock, java.util.Random(11))
        val inbox = AuthInbox(store, notifier, { true }, { AID })
        val sender = AuthDecisionSender(api, clock)
        fun vm(rid: String = RID) = ApprovalViewModel(rid, store, inbox, sender, view = { api.authView(it) }, requireFingerprint = { fingerprint },
            deviceSecure = { secure }, scope = scope.backgroundScope, nowS = clock, retryDelayMs = 3_000)
    }

    private fun TestScope.env(n: Int = 47) = Env(this).also { it.store.accept(ring(n = n)) }
    private fun lastBody() = api.decisions.last().second
    private fun wrong(c: List<Int>, n: Int = 47) = c.first { it != n }

    @Test fun rendersFromTheStoredPushWithStableChoices() = runTest {
        val e = env()
        val vm = e.vm(); vm.start(); runCurrent()
        val ui = vm.ui.value
        assertEquals(ApprovalPhase.Choose, ui.phase)
        assertEquals(e.store.get(RID)!!.choices, ui.choices)
        assertEquals(1, ui.choices.count { it == 47 })
        assertEquals(120L, ui.secondsLeft)
        assertEquals("+61••••••678", ui.maskedMobile)
        // recreation (rotation / process death): the same three numbers in the same order
        assertEquals(ui.choices, e.vm().also { it.start() }.ui.value.choices)
    }

    @Test fun correctNumberWithFingerprintPromptsThenSendsUvTrue() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        vm.onChoose(47)
        assertEquals(ApprovalPhase.Prompting, vm.ui.value.phase)
        assertTrue(api.decisions.isEmpty())
        vm.onVerified(true); runCurrent()
        assertEquals(ApprovalPhase.Approved, vm.ui.value.phase)
        assertTrue(lastBody().contains("\"chosen_number\":47")); assertTrue(lastBody().contains("\"uv\":true")); assertTrue(lastBody().contains("\"decision\":\"approve\""))
        assertTrue(e.store.isSpent(RID, ST)); assertEquals(listOf(RID), notifier.cancelled)
    }

    @Test fun cancelledPromptSendsNothing() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        vm.onChoose(47); vm.onVerified(false); runCurrent()
        assertEquals(ApprovalPhase.Choose, vm.ui.value.phase); assertTrue(api.decisions.isEmpty())
    }

    @Test fun wrongNumberAlsoPromptsSoThePromptNeverRevealsTheAnswer() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        val w = wrong(vm.ui.value.choices)
        vm.onChoose(w)
        assertEquals(ApprovalPhase.Prompting, vm.ui.value.phase)
        api.decisionAnswers += { AuthDecisionOutcome.Ok("denied") }
        vm.onVerified(true); runCurrent()
        assertEquals(ApprovalPhase.WrongNumber, vm.ui.value.phase)
        assertTrue(lastBody().contains("\"chosen_number\":$w")); assertTrue(lastBody().contains("\"decision\":\"approve\""))
        assertTrue(e.store.isSpent(RID, ST))
    }

    @Test fun settingOffSendsAtOnceWithUvFalse() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.Approved, vm.ui.value.phase); assertTrue(lastBody().contains("\"uv\":false"))
    }

    @Test fun noScreenLockWithTheSettingOnDoesNotApprove() = runTest {
        secure = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.NoScreenLock, vm.ui.value.phase); assertTrue(api.decisions.isEmpty())
        api.decisionAnswers += { AuthDecisionOutcome.Ok("denied") }
        vm.onDeny(AuthChoice.DECLINED); runCurrent()                      // deny still works
        assertEquals(ApprovalPhase.Denied, vm.ui.value.phase)
    }

    @Test fun denyAndNotMeNeverPromptAndSendUvFalse() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.Ok("denied") }
        vm.onDeny(AuthChoice.NOT_ME); runCurrent()
        assertEquals(ApprovalPhase.Denied, vm.ui.value.phase)
        assertTrue(lastBody().contains("\"reason\":\"not_me\"")); assertTrue(lastBody().contains("\"uv\":false")); assertTrue(lastBody().contains("\"chosen_number\":null"))
    }

    @Test fun alreadyDecidedAndExpiredAnswers() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.Conflict("already_decided") }
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.AlreadyDecided, vm.ui.value.phase)
        val e2 = Env(this).also { it.store.accept(ring()) }; val vm2 = e2.vm(); vm2.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.Conflict("expired") }
        vm2.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.Expired, vm2.ui.value.phase)
    }

    @Test fun notFoundAndRemovedAnswers() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.NotFound }
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.NotValid, vm.ui.value.phase)
        val e2 = Env(this).also { it.store.accept(ring()) }; val vm2 = e2.vm(); vm2.start(); runCurrent()
        api.decisionAnswers += { throw DeviceRemovedException() }
        vm2.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.Removed, vm2.ui.value.phase)
    }

    @Test fun offlineIsRetriedUntilItWorks() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.RetryLater(null) }; api.decisionAnswers += { AuthDecisionOutcome.RetryLater(503) }
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.Offline, vm.ui.value.phase)
        advanceTimeBy(3_001); runCurrent()
        assertEquals(ApprovalPhase.Offline, vm.ui.value.phase)
        advanceTimeBy(3_001); runCurrent()
        assertEquals(ApprovalPhase.Approved, vm.ui.value.phase)
        assertEquals(3, api.decisions.size)
    }

    @Test fun offlineIsNeverRetriedAfterExpiry() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        repeat(100) { api.decisionAnswers += { AuthDecisionOutcome.RetryLater(null) } }
        advanceTimeBy(110_000); runCurrent()
        vm.onChoose(47); runCurrent()
        advanceTimeBy(20_000); runCurrent()
        assertEquals(ApprovalPhase.Expired, vm.ui.value.phase)
        val sent = api.decisions.size
        advanceTimeBy(60_000); runCurrent()
        assertEquals(sent, api.decisions.size)
        assertTrue(sent <= 5)
    }

    @Test fun countdownExpiresTheScreenAndCancelsTheNotification() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        advanceTimeBy(60_000); runCurrent()
        assertEquals(60L, vm.ui.value.secondsLeft)
        advanceTimeBy(61_000); runCurrent()
        assertEquals(ApprovalPhase.Expired, vm.ui.value.phase)
        assertEquals(listOf(RID), notifier.cancelled)
        vm.onChoose(47); runCurrent(); assertTrue(api.decisions.isEmpty())
    }

    @Test fun authResolvedWhileOpenEndsTheScreen() = runTest {
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        e.inbox.onResolved(RID); runCurrent()
        assertEquals(ApprovalPhase.AlreadyDecided, vm.ui.value.phase)
    }

    @Test fun optionalGetAddsRequesterOrEndsEarly() = runTest {
        api.view = { AuthViewOutcome.Ok("pending", AuthRequester("web", null, "203.0.113.7", "Chrome on Linux")) }
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        assertEquals("203.0.113.7", vm.ui.value.requester!!.ip); assertEquals(ApprovalPhase.Choose, vm.ui.value.phase)
        api.view = { AuthViewOutcome.Ok("approved", AuthRequester(null, null, null, null)) }
        val e2 = Env(this).also { it.store.accept(ring()) }; val vm2 = e2.vm(); vm2.start(); runCurrent()
        assertEquals(ApprovalPhase.AlreadyDecided, vm2.ui.value.phase)
    }

    @Test fun getFailureNeverBlocksTheScreen() = runTest {
        api.view = { throw java.io.IOException("x") }
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        assertEquals(ApprovalPhase.Choose, vm.ui.value.phase); assertNull(vm.ui.value.requester)
    }

    @Test fun unknownOrDecidedRidShowsNotValid() = runTest {
        val e = Env(this)
        val vm = e.vm(); vm.start(); runCurrent()
        assertEquals(ApprovalPhase.NotValid, vm.ui.value.phase)
        e.store.markDone("rq_Resolved00000000000000", elsewhere = true)
        val vm2 = e.vm("rq_Resolved00000000000000"); vm2.start(); runCurrent()
        assertEquals(ApprovalPhase.AlreadyDecided, vm2.ui.value.phase)
    }

    @Test fun doubleTapSendsOnce() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        vm.onChoose(47); vm.onChoose(47); vm.onDeny(AuthChoice.DECLINED); runCurrent()
        assertEquals(1, api.decisions.size)
    }

    @Test fun aNumberNotOfferedIsIgnored() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        val notOffered = (10..99).first { it !in vm.ui.value.choices }
        vm.onChoose(notOffered); runCurrent()
        assertTrue(api.decisions.isEmpty()); assertNotEquals(ApprovalPhase.Approved, vm.ui.value.phase)
        assertFalse(e.store.isSpent(RID, ST))
    }

    @Test fun rateLimitedCanBeTriedAgain() = runTest {
        fingerprint = false
        val e = env(); val vm = e.vm(); vm.start(); runCurrent()
        api.decisionAnswers += { AuthDecisionOutcome.RateLimited(5) }
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.RateLimited, vm.ui.value.phase)
        vm.onChoose(47); runCurrent()
        assertEquals(ApprovalPhase.Approved, vm.ui.value.phase)
    }
}

class AuthNotificationDenyTest {
    @Test fun denyFromTheNotificationPostsDeclinedAndCancels() = kotlinx.coroutines.test.runTest {
        val api = FakeAuthApi(); val n = FakeNotifier(); val c = Clock()
        val store = authStore(c); val inbox = AuthInbox(store, n, { true }, { AID })
        store.accept(ring())
        api.decisionAnswers += { AuthDecisionOutcome.Ok("denied") }
        assertEquals(DecisionResult.Denied, AuthNotificationDeny(store, inbox, AuthDecisionSender(api) { c.now() }, { c.now() }, retryDelayMs = 1).deny(RID))
        assertTrue(api.decisions.single().second.contains("\"reason\":\"declined\""))
        assertEquals(listOf(RID), n.cancelled); assertTrue(store.isSpent(RID, ST))
    }

    @Test fun offlineTwiceKeepsTheNotification() = kotlinx.coroutines.test.runTest {
        val api = FakeAuthApi(); val n = FakeNotifier(); val c = Clock()
        val store = authStore(c); val inbox = AuthInbox(store, n, { true }, { AID })
        store.accept(ring())
        repeat(2) { api.decisionAnswers += { AuthDecisionOutcome.RetryLater(null) } }
        assertEquals(DecisionResult.Offline, AuthNotificationDeny(store, inbox, AuthDecisionSender(api) { c.now() }, { c.now() }, retryDelayMs = 1).deny(RID))
        assertEquals(2, api.decisions.size); assertTrue(n.cancelled.isEmpty()); assertFalse(store.isSpent(RID, ST))
    }
}

class PendingAuthSyncTest {
    private fun view(rid: String = RID, st: String = ST, status: String = "pending", aid: String = AID) = kotlinx.serialization.json.Json.parseToJsonElement(
        """{"request_id":"$rid","status":"$status","client":"web","label":null,"requester":{"ip":"203.0.113.7","ua":"Chrome on Linux"},"ts":$NOW,"exp":${NOW + 120},"account_id":"$aid","n":47,"st":"$st","m":null,"server":"sms.example.com"}""") as kotlinx.serialization.json.JsonObject

    @Test fun storesValidPendingViewsAndResolvesUnlistedOnes() = kotlinx.coroutines.test.runTest {
        val api = FakeAuthApi(); val n = FakeNotifier(); val c = Clock()
        val store = authStore(c); val inbox = AuthInbox(store, n, { true }, { AID })
        store.accept(ring(rid = "rq_Stale0000000000000000", st = "Stale_state_0000000000000000"))
        api.pending = { AuthPendingOutcome.Ok(listOf(view(), view(rid = "rq_Foreign00000000000000", aid = "other"), view(rid = "rq_Done000000000000000000", status = "approved"))) }
        assertEquals(1, PendingAuthSync(api, store, inbox, { true }, { AID }, { c.now() }).sync())
        assertEquals(listOf(RID), store.pending().map { it.rid })
        assertTrue(store.isResolvedElsewhere("rq_Stale0000000000000000"))
    }

    @Test fun failureOrSettingOffChangesNothing() = kotlinx.coroutines.test.runTest {
        val api = FakeAuthApi(); val c = Clock()
        val store = authStore(c); val inbox = AuthInbox(store, FakeNotifier(), { true }, { AID })
        store.accept(ring())
        assertNull(PendingAuthSync(api, store, inbox, { true }, { AID }, { c.now() }).sync())
        api.pending = { AuthPendingOutcome.Ok(emptyList()) }
        assertNull(PendingAuthSync(api, store, inbox, { false }, { AID }, { c.now() }).sync())
        assertEquals(listOf(RID), store.pending().map { it.rid })
    }
}
