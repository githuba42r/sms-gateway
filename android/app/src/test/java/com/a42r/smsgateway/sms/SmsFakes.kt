package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments
import com.a42r.smsgateway.net.SignedJob

class FakeSmsGateway(var permission: Boolean = true, var partsPerText: (String) -> List<String> = { listOf(it) }) : SmsManagerGateway {
    val calls = mutableListOf<List<Any?>>()
    var throwOnSend: Throwable? = null
    /** Set by tests to observe ledger state at the instant SmsManager is called. */
    var onSend: () -> Unit = {}
    override fun hasSendPermission() = permission
    override fun divide(text: String) = partsPerText(text)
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
    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome {
        reports += listOf(jobId, state, segments, reason); return reportResult
    }
}

fun job(id: String = "job-1", to: String = "+61412345678", text: String = "hello", sim: Int? = 2, lease: Long = 1_800_000_120L) =
    SignedJob(id, to, text, sim, lease, "ch")
