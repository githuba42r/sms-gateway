package com.a42r.smsgateway.ui

import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.heartbeat.HeartbeatResult
import kotlin.math.abs

/** One line of the "Ping and verify" result. [Hint] says in plain words what to do when it is not a pass. */
data class VerifyCheck(val id: Id, val state: State, val hint: Hint) {
    enum class Id { Reachable, Registered, Clock, Push }
    enum class State { Pass, Fail, Unknown }
    enum class Hint { None, CheckConnection, CheckClockThenRepair, TryAgainLater, FixClock, PushRetry, PushRejected, NotChecked, RemovedFromServer }
}

/** Pure: turns what one verify run observed into the four checks. A generic 401 never decides blame: clock skew gives a 401 too. */
object PairingVerify {
    const val MAX_SKEW_MS = 5 * 60_000L

    fun build(token: TokenSyncResult, hb: HeartbeatResult?, skewMs: Long?, removed: Boolean = false): List<VerifyCheck> {
        if (removed) return listOf(
            VerifyCheck(VerifyCheck.Id.Reachable, VerifyCheck.State.Pass, VerifyCheck.Hint.None),
            VerifyCheck(VerifyCheck.Id.Registered, VerifyCheck.State.Fail, VerifyCheck.Hint.RemovedFromServer),
            VerifyCheck(VerifyCheck.Id.Clock, VerifyCheck.State.Unknown, VerifyCheck.Hint.NotChecked),
            VerifyCheck(VerifyCheck.Id.Push, VerifyCheck.State.Unknown, VerifyCheck.Hint.NotChecked))
        val k = hb?.kind
        val answered = k != null && k != HeartbeatResult.Kind.Network
        val ok = k == HeartbeatResult.Kind.Ok
        val reachable = if (answered) VerifyCheck(VerifyCheck.Id.Reachable, VerifyCheck.State.Pass, VerifyCheck.Hint.None)
            else VerifyCheck(VerifyCheck.Id.Reachable, VerifyCheck.State.Fail, VerifyCheck.Hint.CheckConnection)
        val registered = when {
            ok -> VerifyCheck(VerifyCheck.Id.Registered, VerifyCheck.State.Pass, VerifyCheck.Hint.None)
            k == HeartbeatResult.Kind.Unauthorized -> VerifyCheck(VerifyCheck.Id.Registered, VerifyCheck.State.Fail, VerifyCheck.Hint.CheckClockThenRepair)
            else -> VerifyCheck(VerifyCheck.Id.Registered, VerifyCheck.State.Unknown, if (answered) VerifyCheck.Hint.TryAgainLater else VerifyCheck.Hint.NotChecked)
        }
        val clock = when {
            // A 401 carries the server's Date header too (Task 51): then the clock can be judged although the request was refused.
            (ok || k == HeartbeatResult.Kind.Unauthorized) && skewMs != null -> if (abs(skewMs) <= MAX_SKEW_MS) VerifyCheck(VerifyCheck.Id.Clock, VerifyCheck.State.Pass, VerifyCheck.Hint.None)
                else VerifyCheck(VerifyCheck.Id.Clock, VerifyCheck.State.Fail, VerifyCheck.Hint.FixClock)
            else -> VerifyCheck(VerifyCheck.Id.Clock, VerifyCheck.State.Unknown, VerifyCheck.Hint.NotChecked)
        }
        val push = when (token) {
            TokenSyncResult.Synced, TokenSyncResult.Unchanged -> VerifyCheck(VerifyCheck.Id.Push, VerifyCheck.State.Pass, VerifyCheck.Hint.None)
            TokenSyncResult.RetryLater -> VerifyCheck(VerifyCheck.Id.Push, VerifyCheck.State.Fail, VerifyCheck.Hint.PushRetry)
            TokenSyncResult.Rejected, TokenSyncResult.Insecure -> VerifyCheck(VerifyCheck.Id.Push, VerifyCheck.State.Fail, VerifyCheck.Hint.PushRejected)
            TokenSyncResult.PairingInvalid, TokenSyncResult.NotPaired, TokenSyncResult.Removed -> VerifyCheck(VerifyCheck.Id.Push, VerifyCheck.State.Unknown, VerifyCheck.Hint.NotChecked)
        }
        return listOf(reachable, registered, clock, push)
    }
}
