package com.a42r.smsgateway.auth

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.AccountOutcome
import com.a42r.smsgateway.net.CursorOutcome
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.MessagesOutcome
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.net.SignedJob
import com.a42r.smsgateway.net.TokenUpdateOutcome
import com.a42r.smsgateway.net.UploadItem

const val RID = "rq_AbCdEfGhIjKlMnOpQrSt"
const val ST = "St4te_0123456789abcdefABCDEFghij"
const val AID = "acct_0123456789abcdef"
const val NOW = 1_766_620_800L

fun ring(rid: String = RID, st: String = ST, n: Int = 47, exp: Long = NOW + 120, m: String? = "+61412345678", ts: Long = NOW) =
    AuthRing(rid, ts, AID, n, st, exp, m)

/** `auth` doorbell JSON (sorted keys, as the server writes it); [extra] overrides/adds raw JSON values. */
fun authJson(pushId: String = "pa_ring_0001", extra: Map<String, String> = emptyMap()): String {
    val f = linkedMapOf(
        "aid" to "\"$AID\"", "challenge_key" to "\"ck\"", "exp" to "${NOW + 120}", "m" to "\"+61412345678\"", "n" to "47",
        "push_id" to "\"$pushId\"", "rid" to "\"$RID\"", "server_url" to "\"https://sms.example.com\"", "st" to "\"$ST\"", "ts" to "$NOW",
        "type" to "\"auth\"", "v" to "1",
    )
    f.putAll(extra)
    return f.entries.filter { it.value != "<absent>" }.joinToString(",", "{", "}") { "\"${it.key}\":${it.value}" }
}

class FakeNotifier : AuthNotifier {
    val shown = mutableListOf<String>()
    val cancelled = mutableListOf<String>()
    var cancelledAll = 0
    override fun show(a: StoredAuth) { shown += a.rid }
    override fun cancel(rid: String) { cancelled += rid }
    override fun cancelAll() { cancelledAll++ }
}

class Clock(var s: Long = NOW) { fun now() = s }

fun authStore(clock: Clock, seed: Long = 7) = AuthRequestStore(MemoryKv(), { clock.now() }, java.util.Random(seed))

/** GatewayApi with scripted phone-auth answers; every other call fails the test. */
class FakeAuthApi : GatewayApi {
    val decisions = mutableListOf<Pair<String, String>>()
    val decisionAnswers = ArrayDeque<() -> AuthDecisionOutcome>()
    var view: () -> AuthViewOutcome = { AuthViewOutcome.Failed("network") }
    var pending: () -> AuthPendingOutcome = { AuthPendingOutcome.Failed("network") }

    override suspend fun authDecision(rid: String, body: ByteArray): AuthDecisionOutcome {
        decisions += rid to String(body)
        return (decisionAnswers.removeFirstOrNull() ?: { AuthDecisionOutcome.Ok("approved") })()
    }
    override suspend fun authView(rid: String) = view()
    override suspend fun authPending() = pending()

    override suspend fun heartbeat(payload: com.a42r.smsgateway.heartbeat.HeartbeatPayload): HeartbeatOutcome = error("unused")
    override suspend fun updateFcmToken(token: String): TokenUpdateOutcome = error("unused")
    override suspend fun pullJob(): SignedJob? = error("unused")
    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = error("unused")
    override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<com.a42r.smsgateway.contacts.Contact>) = error("unused")
    override suspend fun uploadMessages(items: List<UploadItem>): MessagesOutcome = error("unused")
    override suspend fun syncCursor(): CursorOutcome = error("unused")
    override suspend fun account(): AccountOutcome = error("unused")
}
