package com.a42r.smsgateway.sms

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.telephony.SmsManager
import androidx.core.content.ContextCompat

/** The only place SmsManager is touched. Never invoked by tests or by the debug probe. */
class AndroidSmsManagerGateway(private val context: Context) : SmsManagerGateway {

    override fun hasSendPermission() =
        ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED

    override fun divide(text: String): List<String> = default().divideMessage(text)

    @Suppress("DEPRECATION")
    private fun default(): SmsManager =
        if (Build.VERSION.SDK_INT >= 31) context.getSystemService(SmsManager::class.java) else SmsManager.getDefault()

    @Suppress("DEPRECATION")
    private fun forSub(id: Int?): SmsManager = when {
        id == null || id < 0 -> default()
        Build.VERSION.SDK_INT >= 31 -> context.getSystemService(SmsManager::class.java).createForSubscriptionId(id)
        else -> SmsManager.getSmsManagerForSubscriptionId(id)
    }

    override fun sendMultipart(jobId: String, subscriptionId: Int?, to: String, parts: List<String>) {
        val sent = ArrayList<PendingIntent>(parts.size)
        val delivered = ArrayList<PendingIntent>(parts.size)
        parts.indices.forEach { i ->
            sent += pending(jobId, "sent", i, parts.size)
            delivered += pending(jobId, "delivered", i, parts.size)
        }
        forSub(subscriptionId).sendMultipartTextMessage(to, null, ArrayList(parts), sent, delivered)
    }

    /** Explicit (our non-exported receiver), immutable, made unique by a data URI (extras do not distinguish PendingIntents). */
    private fun pending(jobId: String, kind: String, index: Int, count: Int): PendingIntent {
        val intent = Intent(SmsResultReceiver.ACTION).setClass(context, SmsResultReceiver::class.java)
            .setData(Uri.parse("smsgw://job/$jobId/$kind/$index"))
            .putExtra(SmsResultReceiver.EXTRA_JOB, jobId).putExtra(SmsResultReceiver.EXTRA_KIND, kind)
            .putExtra(SmsResultReceiver.EXTRA_INDEX, index).putExtra(SmsResultReceiver.EXTRA_COUNT, count)
        val code = (jobId.hashCode() * 31 + index) * 2 + if (kind == "sent") 0 else 1
        return PendingIntent.getBroadcast(context, code, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}
