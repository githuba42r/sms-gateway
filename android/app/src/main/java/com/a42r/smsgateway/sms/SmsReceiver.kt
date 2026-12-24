package com.a42r.smsgateway.sms

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Telephony
import android.telephony.SmsMessage
import android.util.Log
import androidx.core.content.ContextCompat
import com.a42r.smsgateway.work.GatewayEntryPoint
import dagger.hilt.android.EntryPointAccessors
import java.util.concurrent.Executors

/**
 * SMS_RECEIVED, as an ordinary (not default) SMS app holding RECEIVE_SMS: the default SMS app still stores and shows the message;
 * this app only copies it to the user's own server. Exported (the broadcast comes from the system) and guarded by BROADCAST_SMS,
 * so only the telephony stack can deliver it. Without RECEIVE_SMS (or unpaired) it does nothing.
 *
 * The parts are decoded here and written to the Room outbox on a background thread inside goAsync BEFORE the broadcast is
 * finished; then the `upload-inbound` work is enqueued. Nothing about the message (sender, text, key) is logged.
 */
class SmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECEIVE_SMS) != PackageManager.PERMISSION_GRANTED) return
        val receivedAt = System.currentTimeMillis()
        val app = context.applicationContext
        val pending = goAsync()
        EXECUTOR.execute {
            try {
                val parts = decode(intent)
                val ep = EntryPointAccessors.fromApplication(app, GatewayEntryPoint::class.java)
                val n = ep.inboundIntake().accept(parts, subscriptionId(intent), receivedAt)
                Log.i(TAG, "inbound stored count=$n parts=${parts.size}")
            } catch (e: Exception) {
                Log.w(TAG, "inbound not stored: ${e.javaClass.simpleName}")
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        private const val TAG = "GwInbound"
        /** One thread: broadcasts are written in arrival order and never in parallel. */
        private val EXECUTOR = Executors.newSingleThreadExecutor { r -> Thread(r, "gw-sms-in") }

        /** Each PDU: the platform's SmsMessage for sender, text and time (it knows every format and shift table), plus our 3GPP
         *  decoder for the concatenation header (the platform does not expose it) and as a fallback when the platform cannot decode. */
        fun decode(intent: Intent): List<SmsPart> {
            val format = intent.getStringExtra("format")
            @Suppress("DEPRECATION")
            val pdus = (intent.extras?.get("pdus") as? Array<*>)?.filterIsInstance<ByteArray>()
            if (pdus.isNullOrEmpty()) {
                return Telephony.Sms.Intents.getMessagesFromIntent(intent).orEmpty().filterNotNull()
                    .map { SmsPart(it.displayOriginatingAddress, it.messageBody.orEmpty(), it.timestampMillis, null) }
            }
            return pdus.mapNotNull { pdu ->
                val mine = if (format == null || format == "3gpp") SmsPdu.parseDeliver(pdu) else null
                val platform = try { if (format != null) SmsMessage.createFromPdu(pdu, format) else @Suppress("DEPRECATION") SmsMessage.createFromPdu(pdu) }
                    catch (e: Exception) { null }
                val body = platform?.messageBody ?: mine?.body ?: return@mapNotNull null
                SmsPart(platform?.displayOriginatingAddress ?: mine?.address, body, platform?.timestampMillis ?: mine?.timestampMs, mine?.concat)
            }
        }

        /** The subscription the SMS arrived on (extra names differ by Android version and OEM); -1 = unknown. */
        fun subscriptionId(intent: Intent): Int {
            for (k in listOf("android.telephony.extra.SUBSCRIPTION_INDEX", "subscription", "subscription_id", "sub_id")) {
                val v = intent.getIntExtra(k, Int.MIN_VALUE)
                if (v != Int.MIN_VALUE) return v
            }
            return -1
        }
    }
}
