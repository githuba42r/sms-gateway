package com.a42r.smsgateway.sms

import android.Manifest
import androidx.core.net.toUri
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.telephony.SmsManager
import android.telephony.SubscriptionManager
import androidx.core.content.ContextCompat

/** The only place SmsManager is touched. Never invoked by tests or by the debug probe. */
class AndroidSmsManagerGateway(private val context: Context) : SmsManagerGateway {

    override fun hasSendPermission() =
        ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED

    override fun divide(subscriptionId: Int?, text: String): List<String> = forSub(subscriptionId).divideMessage(text)

    /** Active subscriptions only. Without READ_PHONE_STATE the id cannot be verified: treated as invalid (the job fails, nothing is sent). */
    @Suppress("MissingPermission")
    override fun isValidSubscription(subscriptionId: Int): Boolean = try {
        context.getSystemService(SubscriptionManager::class.java)?.getActiveSubscriptionInfo(subscriptionId) != null
    } catch (e: SecurityException) { false }

    @Suppress("MissingPermission")
    override fun simCountryIso(subscriptionId: Int?): String? = try {
        val sm = context.getSystemService(SubscriptionManager::class.java)
        val id = subscriptionId?.takeIf { it >= 0 } ?: SubscriptionManager.getDefaultSmsSubscriptionId()
        sm?.getActiveSubscriptionInfo(id)?.countryIso?.takeIf { it.isNotBlank() }
    } catch (e: SecurityException) { null }

    @Suppress("DEPRECATION")
    private fun default(): SmsManager =
        if (Build.VERSION.SDK_INT >= 31) context.getSystemService(SmsManager::class.java) else SmsManager.getDefault()

    @Suppress("DEPRECATION")
    internal fun forSub(id: Int?): SmsManager = when {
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

    /**
     * Explicit (our non-exported receiver), made unique by a data URI (extras do not distinguish PendingIntents).
     * The DELIVERY intent must be FLAG_MUTABLE: the telephony stack fills in the status report `pdu`/`format` extras, which an
     * immutable PendingIntent silently drops. The component stays explicit, so no other app can receive or hijack it.
     */
    private fun pending(jobId: String, kind: String, index: Int, count: Int): PendingIntent {
        val intent = Intent(SmsResultReceiver.ACTION).setClass(context, SmsResultReceiver::class.java)
            .setData("smsgw://job/$jobId/$kind/$index".toUri())
            .putExtra(SmsResultReceiver.EXTRA_JOB, jobId).putExtra(SmsResultReceiver.EXTRA_KIND, kind)
            .putExtra(SmsResultReceiver.EXTRA_INDEX, index).putExtra(SmsResultReceiver.EXTRA_COUNT, count)
        val code = (jobId.hashCode() * 31 + index) * 2 + if (kind == "sent") 0 else 1
        val mutability = if (kind == "delivered") (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0) else PendingIntent.FLAG_IMMUTABLE
        return PendingIntent.getBroadcast(context, code, intent, mutability or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}
