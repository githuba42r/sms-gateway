package com.a42r.smsgateway.pairing

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.telephony.SubscriptionManager
import androidx.core.content.ContextCompat

interface SimReader {
    /** Active SIMs; empty when the phone permissions are not granted. */
    fun read(): List<SimInfo>
}

class AndroidSimReader(private val context: Context, private val mmsMaxBytes: (Int) -> Int? = { null }) : SimReader {
    @Suppress("MissingPermission")
    override fun read(): List<SimInfo> {
        val granted = listOf(Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_PHONE_NUMBERS)
            .all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
        if (!granted) return emptyList()
        val sm = context.getSystemService(SubscriptionManager::class.java) ?: return emptyList()
        return try {
            sm.activeSubscriptionInfoList.orEmpty().map { info ->
                val number = if (Build.VERSION.SDK_INT >= 33) sm.getPhoneNumber(info.subscriptionId) else info.number
                SimInfo(info.subscriptionId, number.orEmpty(), info.displayName?.toString(), mmsMaxBytes(info.subscriptionId))
            }
        } catch (_: SecurityException) { emptyList() }
    }
}
