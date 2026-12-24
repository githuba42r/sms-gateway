package com.a42r.smsgateway.sms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.telephony.SmsMessage
import android.util.Log
import com.a42r.smsgateway.data.PartKind
import com.a42r.smsgateway.work.GatewayEntryPoint
import com.a42r.smsgateway.work.WorkScheduler
import dagger.hilt.android.EntryPointAccessors
import kotlin.concurrent.thread

/** Per-part sent/delivery callbacks from the telephony stack (non-exported). Records them and queues the aggregate report. */
class SmsResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val job = intent.getStringExtra(EXTRA_JOB) ?: return
        val kind = when (intent.getStringExtra(EXTRA_KIND)) { "sent" -> PartKind.SENT; "delivered" -> PartKind.DELIVERED; else -> return }
        val index = intent.getIntExtra(EXTRA_INDEX, -1)
        val code = resultCode
        val status = if (kind == PartKind.DELIVERED) deliveryStatus(intent) else null
        val errorCode = if (kind == PartKind.SENT && intent.hasExtra("errorCode")) intent.getIntExtra("errorCode", 0) else null
        val pending = goAsync()
        thread(name = "sms-result") {                       // ledger commit + WorkManager lookup stay off the main thread
            try {
                val ep = EntryPointAccessors.fromApplication(context.applicationContext, GatewayEntryPoint::class.java)
                val rec = ep.ledger().applyPart(job, kind, index, code, status)
                Log.d(TAG, "part $kind#$index code=$code errorCode=$errorCode tpStatus=$status desired=${rec?.desired}")
                if (rec?.desired != null) WorkScheduler.scheduleReport(context.applicationContext)
            } catch (e: Exception) { Log.w(TAG, "result handling failed: ${e.javaClass.simpleName}") } finally { pending.finish() }
        }
    }

    /** TP-ST of the status report in the delivery intent's `pdu` extra (3GPP only, see [SmsStatusReport.tpStatus]); null = no usable pdu. */
    private fun deliveryStatus(intent: Intent): Int? {
        val pdu = intent.getByteArrayExtra("pdu") ?: return null
        return SmsStatusReport.tpStatus(pdu, intent.getStringExtra("format")) { b, f -> SmsMessage.createFromPdu(b, f)?.status }
    }

    companion object {
        const val ACTION = "com.a42r.smsgateway.SMS_RESULT"
        const val EXTRA_JOB = "job"; const val EXTRA_KIND = "kind"; const val EXTRA_INDEX = "index"; const val EXTRA_COUNT = "count"
        private const val TAG = "GwSms"
    }
}
