package com.a42r.smsgateway.sms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.a42r.smsgateway.data.PartKind
import com.a42r.smsgateway.work.GatewayEntryPoint
import com.a42r.smsgateway.work.WorkScheduler
import dagger.hilt.android.EntryPointAccessors

/** Per-part sent/delivery callbacks from the telephony stack (non-exported). Records them and queues the aggregate report. */
class SmsResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val job = intent.getStringExtra(EXTRA_JOB) ?: return
        val kind = when (intent.getStringExtra(EXTRA_KIND)) { "sent" -> PartKind.SENT; "delivered" -> PartKind.DELIVERED; else -> return }
        val index = intent.getIntExtra(EXTRA_INDEX, -1)
        val ep = EntryPointAccessors.fromApplication(context.applicationContext, GatewayEntryPoint::class.java)
        val rec = ep.ledger().applyPart(job, kind, index, resultCode)
        Log.d(TAG, "part $kind#$index code=$resultCode desired=${rec?.desired}")
        if (rec?.desired != null) WorkScheduler.scheduleReport(context)
    }

    companion object {
        const val ACTION = "com.a42r.smsgateway.SMS_RESULT"
        const val EXTRA_JOB = "job"; const val EXTRA_KIND = "kind"; const val EXTRA_INDEX = "index"; const val EXTRA_COUNT = "count"
        private const val TAG = "GwSms"
    }
}
