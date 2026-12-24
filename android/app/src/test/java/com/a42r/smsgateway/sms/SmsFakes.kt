package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.net.SignedJob

fun testLimiter(kv: com.a42r.smsgateway.data.KeyValueStore = com.a42r.smsgateway.data.MemoryKv(), now: () -> Long = { 1_800_000_000L }) =
    SendLimiter(kv, listOf("+1900", "+449", "+6119", "+611900"), mapOf("AU" to "61", "GB" to "44"), now)

class FakeSmsGateway(var permission: Boolean = true, var partsPerText: (String) -> List<String> = { listOf(it) }) : SmsManagerGateway {
    /** null = every subscription id is valid. */
    var validSubscriptions: Set<Int>? = null
    var countryIso: String? = null
    val divideSubs = mutableListOf<Int?>()
    override fun isValidSubscription(subscriptionId: Int) = validSubscriptions?.contains(subscriptionId) ?: true
    override fun simCountryIso(subscriptionId: Int?) = countryIso
    val calls = mutableListOf<List<Any?>>()
    var throwOnSend: Throwable? = null
    /** Set by tests to observe ledger state at the instant SmsManager is called. */
    var onSend: () -> Unit = {}
    override fun hasSendPermission() = permission
    override fun divide(subscriptionId: Int?, text: String): List<String> { divideSubs += subscriptionId; return partsPerText(text) }
    override fun sendMultipart(jobId: String, subscriptionId: Int?, to: String, parts: List<String>) {
        onSend(); calls += listOf(jobId, subscriptionId, to, parts)
        throwOnSend?.let { throw it }
    }
}

class FakeApi : GatewayApi {
    val pulls = ArrayDeque<Any?>()           // SignedJob | null | Throwable
    var pullCount = 0
    var endless: (() -> SignedJob)? = null
    val reports = mutableListOf<List<Any?>>()
    var reportResult: ReportOutcome = ReportOutcome.Accepted
    override suspend fun pullJob(): SignedJob? {
        pullCount++
        endless?.let { return it() }
        val n = if (pulls.isEmpty()) null else pulls.removeFirst()
        if (n is Throwable) throw n
        return n as SignedJob?
    }
    val tokenCalls = mutableListOf<String>()
    var tokenResult: com.a42r.smsgateway.net.TokenUpdateOutcome = com.a42r.smsgateway.net.TokenUpdateOutcome.Ok
    var tokenThrow: Throwable? = null
    override suspend fun updateFcmToken(token: String): com.a42r.smsgateway.net.TokenUpdateOutcome {
        tokenCalls += token; tokenThrow?.let { throw it }; return tokenResult
    }
    var accountResult: com.a42r.smsgateway.net.AccountOutcome = com.a42r.smsgateway.net.AccountOutcome.Failed("none")
    var accountCalls = 0
    override suspend fun account(): com.a42r.smsgateway.net.AccountOutcome { accountCalls++; return accountResult }
    val heartbeats = mutableListOf<com.a42r.smsgateway.heartbeat.HeartbeatPayload>()
    var heartbeatResult: com.a42r.smsgateway.net.HeartbeatOutcome = com.a42r.smsgateway.net.HeartbeatOutcome.Ok(1_800_000_000L, 3600)
    var heartbeatThrow: Throwable? = null
    val callLog = mutableListOf<String>()
    override suspend fun heartbeat(payload: com.a42r.smsgateway.heartbeat.HeartbeatPayload): com.a42r.smsgateway.net.HeartbeatOutcome {
        callLog += "heartbeat"; heartbeats += payload; heartbeatThrow?.let { throw it }; return heartbeatResult
    }
    override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<com.a42r.smsgateway.contacts.Contact>) =
        com.a42r.smsgateway.net.ContactsPageOutcome.Ok
    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome {
        reports += listOf(jobId, state, segments, reason); return reportResult
    }
    /** Task 17: device messages upload + sync cursor, scripted in [FakeMessagesApi]. */
    val messages = FakeMessagesApi()
    override suspend fun uploadMessages(items: List<com.a42r.smsgateway.net.UploadItem>) = messages.upload(items)
    override suspend fun syncCursor() = messages.syncCursor()
}

fun job(id: String = "job-1", to: String = "+61412345678", text: String = "hello", sim: Int? = 2, lease: Long = 1_800_000_120L) =
    SignedJob(id, to, text, sim, lease, "ch")
