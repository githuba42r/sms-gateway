package com.a42r.smsgateway.auth

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Every state of the approval screen (§5.1, §5.3). */
enum class ApprovalPhase {
    Loading, Choose, Prompting, Sending, Offline, Approved, WrongNumber, Denied, AlreadyDecided, Expired, NotValid, NoScreenLock,
    RateLimited, Removed, Rejected;

    /** The request can still be answered from this state (the countdown runs, a number or Deny can be tapped). */
    val open: Boolean get() = this == Choose || this == Prompting || this == NoScreenLock || this == RateLimited
}

data class ApprovalUi(
    val phase: ApprovalPhase = ApprovalPhase.Loading,
    val choices: List<Int> = emptyList(),
    val secondsLeft: Long = 0,
    /** Request time (epoch s, server clock). */
    val requestTs: Long = 0,
    /** "+61••••••678" when the sign-in used a mobile number; null otherwise. */
    val maskedMobile: String? = null,
    /** From the optional signed GET; null until (and unless) it succeeds. */
    val requester: AuthRequester? = null,
)

/**
 * The approval screen's logic, free of Android (the Activity hosts it in a retained ViewModel, so it survives rotation; after process
 * death it is rebuilt from the stored ring by rid, with the same three numbers).
 *
 * - Renders from the stored push alone; the signed GET runs once in the background and only adds the requester or ends the screen
 *   early when the server says the request is no longer pending. A GET failure changes nothing.
 * - A tap on ANY number goes through the same gate (fingerprint prompt when the setting is on), so whether a prompt appears never
 *   tells which number is right. A wrong number is sent as an approve with that number: the server records the refusal (§3.2.6).
 * - Deny / It wasn't me never ask and send uv=false.
 * - A network failure is retried every [retryDelayMs] while the screen is open and before `exp`, never later.
 * - Every final answer marks the request used (ledger) and cancels its notification.
 */
class ApprovalViewModel(
    private val rid: String,
    private val store: AuthRequestStore,
    private val inbox: AuthInbox,
    private val sender: AuthDecisionSender,
    private val view: suspend (String) -> AuthViewOutcome,
    private val requireFingerprint: () -> Boolean,
    private val deviceSecure: () -> Boolean,
    private val scope: CoroutineScope,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 },
    private val retryDelayMs: Long = 3_000,
) {
    private val _ui = MutableStateFlow(ApprovalUi())
    val ui: StateFlow<ApprovalUi> = _ui.asStateFlow()
    private var ring: AuthRing? = null
    private var pendingChoice: Int? = null
    private var sendJob: Job? = null
    private var started = false

    fun start() {
        if (started) return
        started = true
        val rec = store.get(rid)
        if (rec == null) { _ui.value = ApprovalUi(if (store.isResolvedElsewhere(rid)) ApprovalPhase.AlreadyDecided else ApprovalPhase.NotValid); return }
        ring = rec.ring()
        _ui.value = ApprovalUi(ApprovalPhase.Choose, rec.choices, (rec.exp - nowS()).coerceAtLeast(0), rec.ts, AuthMask.mobile(rec.m))
        if (rec.exp <= nowS()) { finish(ApprovalPhase.Expired, elsewhere = false); return }
        scope.launch { tick() }
        scope.launch { enrich() }
        scope.launch {
            store.changes.collect {
                if (_ui.value.phase.open && store.isResolvedElsewhere(rid)) finish(ApprovalPhase.AlreadyDecided, elsewhere = true)
            }
        }
    }

    /** A tap on one of the three numbers. */
    fun onChoose(number: Int) {
        val r = ring ?: return
        val p = _ui.value.phase
        if (!(p == ApprovalPhase.Choose || p == ApprovalPhase.NoScreenLock || p == ApprovalPhase.RateLimited) || number !in _ui.value.choices) return
        when (BiometricGate.decide(requireFingerprint(), deviceSecure())) {
            BiometricGate.Prompt -> { pendingChoice = number; set(ApprovalPhase.Prompting) }
            BiometricGate.SendWithoutPrompt -> send(r, AuthChoice.Approve(number, uv = false))
            BiometricGate.NoScreenLock -> set(ApprovalPhase.NoScreenLock)
        }
    }

    /** The BiometricPrompt answered: success sends with uv=true; cancel or failure sends nothing. */
    fun onVerified(success: Boolean) {
        val r = ring ?: return
        if (_ui.value.phase != ApprovalPhase.Prompting) return
        val n = pendingChoice
        pendingChoice = null
        if (success && n != null) send(r, AuthChoice.Approve(n, uv = true)) else set(ApprovalPhase.Choose)
    }

    /** Deny ([AuthChoice.DECLINED]) or It wasn't me ([AuthChoice.NOT_ME]). */
    fun onDeny(reason: String) {
        val r = ring ?: return
        if (!_ui.value.phase.open) return
        pendingChoice = null
        send(r, AuthChoice.Deny(reason))
    }

    private fun send(r: AuthRing, choice: AuthChoice) {
        if (sendJob?.isActive == true) return
        set(ApprovalPhase.Sending)
        sendJob = scope.launch {
            while (true) {
                val res = sender.send(r, choice)
                if (res == DecisionResult.Offline) {
                    if (nowS() >= r.exp) { finish(ApprovalPhase.Expired, elsewhere = false); return@launch }
                    set(ApprovalPhase.Offline)
                    delay(retryDelayMs)
                    if (nowS() >= r.exp) { finish(ApprovalPhase.Expired, elsewhere = false); return@launch }
                    set(ApprovalPhase.Sending)
                    continue
                }
                when (res) {
                    DecisionResult.Approved -> finish(ApprovalPhase.Approved, false)
                    DecisionResult.Denied -> finish(if (choice is AuthChoice.Approve && choice.chosen != r.n) ApprovalPhase.WrongNumber else ApprovalPhase.Denied, false)
                    DecisionResult.AlreadyDecided -> finish(ApprovalPhase.AlreadyDecided, true)
                    DecisionResult.Expired -> finish(ApprovalPhase.Expired, false)
                    DecisionResult.NotValid -> finish(ApprovalPhase.NotValid, false)
                    DecisionResult.Removed -> finish(ApprovalPhase.Removed, false)
                    DecisionResult.Rejected -> finish(ApprovalPhase.Rejected, false)
                    DecisionResult.RateLimited -> set(ApprovalPhase.RateLimited)
                    DecisionResult.Offline -> {}
                }
                return@launch
            }
        }
    }

    private suspend fun tick() {
        val r = ring ?: return
        while (true) {
            val left = (r.exp - nowS()).coerceAtLeast(0)
            _ui.update { it.copy(secondsLeft = left) }
            val p = _ui.value.phase
            if (left <= 0) { if (p.open || p == ApprovalPhase.Offline) { sendJob?.cancel(); finish(ApprovalPhase.Expired, false) }; return }
            if (!p.open && p != ApprovalPhase.Sending && p != ApprovalPhase.Offline) return
            delay(1_000)
        }
    }

    private suspend fun enrich() {
        val out = try { view(rid) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { return }
        when (out) {
            is AuthViewOutcome.Ok -> when {
                out.status == "pending" -> _ui.update { it.copy(requester = out.requester) }
                !_ui.value.phase.open -> {}
                out.status == "expired" -> finish(ApprovalPhase.Expired, false)
                else -> finish(ApprovalPhase.AlreadyDecided, true)
            }
            AuthViewOutcome.NotFound -> if (_ui.value.phase.open) finish(ApprovalPhase.NotValid, false)
            is AuthViewOutcome.Failed -> {}
        }
    }

    private fun finish(phase: ApprovalPhase, elsewhere: Boolean) {
        set(phase)
        inbox.onDone(rid, elsewhere)
    }

    private fun set(p: ApprovalPhase) = _ui.update { it.copy(phase = p) }
}

/** Display masks: never the full number or account on the approval screen. */
object AuthMask {
    /** "+61412345678" -> "+61••••••678": the country part and the last three digits only. */
    fun mobile(m: String?): String? {
        if (m == null || m.length < 8 || !m.startsWith("+")) return null
        val digits = m.drop(1)
        return "+" + digits.take(2) + "•".repeat((digits.length - 5).coerceAtLeast(1)) + digits.takeLast(3)
    }
}
