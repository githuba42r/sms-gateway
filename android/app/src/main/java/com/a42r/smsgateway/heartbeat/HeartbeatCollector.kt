package com.a42r.smsgateway.heartbeat

import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import androidx.core.content.ContextCompat
import com.a42r.smsgateway.R
import com.a42r.smsgateway.pairing.SimInfo
import com.a42r.smsgateway.pairing.SimReader

/** The only network values the server is ever sent. */
enum class NetworkKind(val wire: String) { Wifi("wifi"), Cellular("cellular"), Ethernet("ethernet"), None("none") }

object NetworkMapper {
    /** Ethernet beats Wi-Fi beats cellular; no validated internet-capable network means none. */
    fun kind(connected: Boolean, wifi: Boolean, cellular: Boolean, ethernet: Boolean): NetworkKind = when {
        !connected -> NetworkKind.None
        ethernet -> NetworkKind.Ethernet
        wifi -> NetworkKind.Wifi
        cellular -> NetworkKind.Cellular
        else -> NetworkKind.None
    }
}

/** Raw `ACTION_BATTERY_CHANGED` values. */
data class BatteryReading(val level: Int, val scale: Int, val charging: Boolean)

/** Every Android-dependent input of a heartbeat, so the collector is a pure function in JVM tests. */
interface DeviceSources {
    fun battery(): BatteryReading?
    fun network(): NetworkKind
    fun appVersion(): String
    fun ignoringBatteryOptimizations(): Boolean
    fun backgroundRestricted(): Boolean
    /** READ_PHONE_STATE and READ_PHONE_NUMBERS both granted. */
    fun hasPhonePermissions(): Boolean
}

/**
 * The body of `POST /api/v1/device/heartbeat`. [battery] null = omitted; [sims] null = omitted (the server then keeps the
 * stored SIM list), an empty list = "this phone has no active SIM".
 */
data class HeartbeatPayload(
    val battery: Int?, val network: String, val appVersion: String, val unrestrictedBattery: Boolean,
    val intervalS: Int, val sims: List<SimInfo>?,
    /** Optional features this phone offers right now (`mms_recv`, `mms_send`); always sent, an empty list means none. */
    val caps: List<String> = emptyList(),
)

/** What the Paired screen shows locally; [charging] is never sent (the server has no such field). */
data class LocalStatus(val battery: Int?, val charging: Boolean?, val network: NetworkKind)

class HeartbeatCollector(
    private val sources: DeviceSources, private val simReader: SimReader,
    private val caps: () -> List<String> = { emptyList() },
    private val intervalS: () -> Int,
) {

    fun collect(): HeartbeatPayload = HeartbeatPayload(
        battery = percent(sources.battery()),
        network = sources.network().wire,
        appVersion = sources.appVersion().take(MAX_STR),
        unrestrictedBattery = sources.ignoringBatteryOptimizations() && !sources.backgroundRestricted(),
        intervalS = HeartbeatSettings.clamp(intervalS()),
        sims = if (sources.hasPhonePermissions()) simReader.read().map { it.copy(number = it.number.take(MAX_NUMBER)) } else null,
        caps = caps(),
    )

    fun local(): LocalStatus { val b = sources.battery(); return LocalStatus(percent(b), b?.charging, sources.network()) }

    private fun percent(b: BatteryReading?): Int? {
        if (b == null || b.scale <= 0 || b.level < 0) return null
        return Math.round(b.level * 100f / b.scale).coerceIn(0, 100)
    }

    private companion object { const val MAX_STR = 32; const val MAX_NUMBER = 64 }
}

class AndroidDeviceSources(private val context: Context) : DeviceSources {
    override fun battery(): BatteryReading? {
        val i = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return null      // sticky: no receiver is kept
        val status = i.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        return BatteryReading(i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), i.getIntExtra(BatteryManager.EXTRA_SCALE, -1),
            status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL)
    }

    override fun network(): NetworkKind {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return NetworkKind.None
        return try {
            val caps = cm.getNetworkCapabilities(cm.activeNetwork ?: return NetworkKind.None) ?: return NetworkKind.None
            NetworkMapper.kind(caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET),
                caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI), caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR),
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))
        } catch (e: SecurityException) { NetworkKind.None }
    }

    /** The display name (`0.1.1-rc.12` on a feature branch), falling back to the plain versionName. */
    override fun appVersion(): String = context.getString(R.string.version_display).ifBlank { com.a42r.smsgateway.BuildConfig.VERSION_NAME }

    override fun ignoringBatteryOptimizations(): Boolean =
        context.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(context.packageName) ?: false

    override fun backgroundRestricted(): Boolean =
        Build.VERSION.SDK_INT >= 28 && (context.getSystemService(ActivityManager::class.java)?.isBackgroundRestricted ?: false)

    override fun hasPhonePermissions(): Boolean =
        listOf(android.Manifest.permission.READ_PHONE_STATE, android.Manifest.permission.READ_PHONE_NUMBERS)
            .all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
}
