package com.a42r.smsgateway.auth

import android.util.Log
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.CancellationException

/** What one decision POST came to, for the screen and the Deny action. */
enum class DecisionResult {
    Approved, Denied, AlreadyDecided, Expired, NotValid, Offline, RateLimited, Removed, Rejected;

    /** Final: the request is over for this phone (the ledger and the notification are updated). Offline/RateLimited may be retried. */
    val final: Boolean get() = this != Offline && this != RateLimited
}

/**
 * Builds the §3.2 body from the stored ring (`decided_ts` = now), signs it with the existing device key through the shared signed
 * client and posts it. 401 `device_unknown`/`device_revoked` already went through the one device-gone handler inside the client.
 * Logs carry the first 6 characters of the rid and the result only.
 */
class AuthDecisionSender(private val api: GatewayApi, private val nowS: () -> Long = { System.currentTimeMillis() / 1000 }) {
    suspend fun send(a: AuthRing, choice: AuthChoice): DecisionResult {
        val body = AuthDecisionBody.json(a, choice, nowS())
        val r = try { map(api.authDecision(a.rid, body)) }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { DecisionResult.Removed }
            catch (e: PairingInvalidException) { DecisionResult.Rejected }
            catch (e: NotPairedException) { DecisionResult.Removed }
            catch (e: Exception) { Log.w(TAG, "decision ${AuthInbox.short(a.rid)} failed: ${e.javaClass.simpleName}"); DecisionResult.Offline }
        Log.i(TAG, "decision ${AuthInbox.short(a.rid)} -> $r")
        return r
    }

    private fun map(o: AuthDecisionOutcome): DecisionResult = when (o) {
        is AuthDecisionOutcome.Ok -> if (o.status == "approved") DecisionResult.Approved else DecisionResult.Denied
        is AuthDecisionOutcome.Conflict -> if (o.code == "expired") DecisionResult.Expired else DecisionResult.AlreadyDecided
        AuthDecisionOutcome.NotFound -> DecisionResult.NotValid
        is AuthDecisionOutcome.Invalid -> if (o.code == "bad_state") DecisionResult.NotValid else DecisionResult.Rejected
        is AuthDecisionOutcome.RateLimited -> DecisionResult.RateLimited
        is AuthDecisionOutcome.RetryLater -> DecisionResult.Offline
    }

    private companion object { const val TAG = "GwAuth" }
}

/**
 * The notification's Deny action (no screen, no prompt, uv=false). One retry after [retryDelayMs] on a network failure, inside the
 * broadcast's short window; if both fail the notification stays, so the user can still open the screen.
 */
class AuthNotificationDeny(
    private val store: AuthRequestStore, private val inbox: AuthInbox, private val sender: AuthDecisionSender,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 }, private val retryDelayMs: Long = 2_000,
) {
    suspend fun deny(rid: String): DecisionResult? {
        val rec = store.get(rid)?.takeIf { it.exp > nowS() } ?: run { inbox.onDone(rid); return null }
        var last: DecisionResult? = null
        repeat(2) { attempt ->
            val r = sender.send(rec.ring(), AuthChoice.Deny(AuthChoice.DECLINED))
            last = r
            if (r.final) { inbox.onDone(rid, elsewhere = r == DecisionResult.AlreadyDecided); return r }
            if (attempt == 0) kotlinx.coroutines.delay(retryDelayMs)
        }
        return last
    }
}
