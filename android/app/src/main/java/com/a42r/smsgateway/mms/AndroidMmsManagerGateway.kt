package com.a42r.smsgateway.mms

import android.app.PendingIntent
import androidx.core.net.toUri
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.core.content.FileProvider
import com.a42r.smsgateway.sms.AndroidSmsManagerGateway
import com.a42r.smsgateway.sms.SmsResultReceiver
import java.io.File

/** Exposes ONLY `files/mms-out/` (res/xml/mms_file_paths.xml), under its own authority, never exported. */
class MmsFileProvider : FileProvider()

/** The only place `SmsManager.sendMultimediaMessage` is called. Never invoked by tests or by the debug probe. */
class AndroidMmsManagerGateway(private val context: Context, private val sms: AndroidSmsManagerGateway) : MmsManagerGateway {
    override fun hasSendPermission() = sms.hasSendPermission()
    override fun isValidSubscription(subscriptionId: Int) = sms.isValidSubscription(subscriptionId)
    override fun simCountryIso(subscriptionId: Int?) = sms.simCountryIso(subscriptionId)

    override fun carrierMaxBytes(subscriptionId: Int?): Int? = try {
        sms.forSub(subscriptionId).carrierConfigValues?.getInt(MMS_CONFIG_MAX_MESSAGE_SIZE, 0)?.let { MmsLimits.plausible(it) }
    } catch (e: Exception) { null }

    override fun send(jobId: String, subscriptionId: Int?, pdu: File) {
        val uri = FileProvider.getUriForFile(context, authority(context), pdu)
        // The platform MMS service reads the PDU through this Uri. The broker is documented to grant it; granting the phone-side packages as
        // well costs nothing and covers builds that do not (verified on the device in the M0 checklist).
        for (pkg in listOf("com.android.phone", "com.android.mms.service")) runCatching { context.grantUriPermission(pkg, uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        sms.forSub(subscriptionId).sendMultimediaMessage(context, uri, null, null, resultIntent(jobId))
    }

    override fun revoke(pdu: File) {
        runCatching { context.revokeUriPermission(FileProvider.getUriForFile(context, authority(context), pdu), Intent.FLAG_GRANT_READ_URI_PERMISSION) }
    }

    /**
     * Explicit (our non-exported receiver), unique per job by a data URI. It must be FLAG_MUTABLE: the platform fills in the result extras
     * (`EXTRA_MMS_DATA`, `EXTRA_MMS_HTTP_STATUS`); an immutable PendingIntent would drop them. The component stays explicit, so nothing else can receive it.
     */
    private fun resultIntent(jobId: String): PendingIntent {
        val intent = Intent(SmsResultReceiver.ACTION).setClass(context, SmsResultReceiver::class.java)
            .setData("smsgw://job/$jobId/mms/0".toUri())
            .putExtra(SmsResultReceiver.EXTRA_JOB, jobId).putExtra(SmsResultReceiver.EXTRA_KIND, SmsResultReceiver.KIND_MMS)
        val mutable = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
        return PendingIntent.getBroadcast(context, jobId.hashCode(), intent, mutable or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    companion object {
        fun authority(context: Context) = context.packageName + ".mms"
        /** `SmsManager.MMS_CONFIG_MAX_MESSAGE_SIZE` */
        const val MMS_CONFIG_MAX_MESSAGE_SIZE = "maxMessageSize"
        const val EXTRA_MMS_DATA = "android.telephony.extra.MMS_DATA"
        const val EXTRA_MMS_HTTP_STATUS = "android.telephony.extra.MMS_HTTP_STATUS"
    }
}
