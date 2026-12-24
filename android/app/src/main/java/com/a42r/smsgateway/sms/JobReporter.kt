package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import com.a42r.smsgateway.data.JobRecord
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.InsecureServerException
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import com.a42r.smsgateway.net.ReportOutcome
import com.a42r.smsgateway.net.Segments

enum class FlushResult { Done, Retry }

/** Pushes the ledger's pending aggregate states to the server. Reports are idempotent, so retries are safe. */
class JobReporter(private val api: GatewayApi, private val ledger: JobLedger, private val state: GatewayState) {

    suspend fun flush(): FlushResult {
        for (rec in ledger.pendingReports()) {
            val steps = if (rec.desired == "delivered" && rec.reported != "sent" && rec.reported != "delivered")
                listOf("sent", "delivered") else listOf(rec.desired!!)
            for (step in steps) {
                val out = try { api.report(rec.jobId, step, segmentsFor(rec, step), if (step == "failed") rec.reason else null) }
                catch (e: PairingInvalidException) { return FlushResult.Done }
                catch (e: NotPairedException) { return FlushResult.Done }
                catch (e: InsecureServerException) { return FlushResult.Done }
                when (out) {
                    ReportOutcome.RetryLater -> return FlushResult.Retry
                    else -> { ledger.markReported(rec.jobId, step); state.setLastJob(step) }
                }
            }
        }
        return FlushResult.Done
    }

    private fun segmentsFor(rec: JobRecord, step: String): Segments? {
        val s = rec.segments()
        if (step == "sent" && rec.desired == "delivered") return Segments(s.total, s.total, 0, 0)   // the earlier step of sent->delivered
        return if (s.sent == 0 && s.delivered == 0 && s.failed == 0) null else s
    }
}
