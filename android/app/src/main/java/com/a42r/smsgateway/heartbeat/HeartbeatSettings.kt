package com.a42r.smsgateway.heartbeat

import androidx.work.ExistingWorkPolicy
import androidx.work.WorkInfo
import com.a42r.smsgateway.data.KeyValueStore
import com.a42r.smsgateway.pairing.SimInfo
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * The phone owns its heartbeat interval (the server's echoed `interval_s` is ignored). WorkManager's periodic minimum is 15 minutes,
 * so the setting is clamped to 900..86400 s; no exact alarms are used. [onChange] re-schedules the periodic work (UPDATE policy).
 * Lives in its own store so unpairing does not reset it.
 */
class HeartbeatSettings(private val kv: KeyValueStore, private val onChange: (Int) -> Unit) {
    var intervalS: Int
        get() = clamp(kv.get(KEY)?.toIntOrNull() ?: DEFAULT_S)
        set(v) { val c = clamp(v); kv.put(KEY, c.toString()); onChange(c) }

    companion object {
        const val MIN_S = 900
        const val MAX_S = 86_400
        const val DEFAULT_S = 3_600
        val PRESETS_S = listOf(900, 1_800, 3_600, 10_800, 21_600, 86_400)
        private const val KEY = "interval_s"
        fun clamp(s: Int) = s.coerceIn(MIN_S, MAX_S)
    }
}

object HeartbeatNowPolicy {
    /**
     * Policy for the unique one-time `heartbeat-now`: a pending or backing-off run is replaced so it runs immediately; a run in
     * progress is followed by exactly one more (the probe may have arrived after its POST); a follow-up already queued is kept.
     */
    fun choose(states: List<WorkInfo.State>): ExistingWorkPolicy = when {
        WorkInfo.State.RUNNING in states -> if (WorkInfo.State.BLOCKED in states || WorkInfo.State.ENQUEUED in states) ExistingWorkPolicy.KEEP else ExistingWorkPolicy.APPEND_OR_REPLACE
        else -> ExistingWorkPolicy.REPLACE
    }
}

data class HeartbeatResult(val timeMs: Long, val kind: Kind, val http: Int?) {
    enum class Kind { Ok, Unauthorized, RateLimited, Rejected, ServerError, Network }
}

/** A SIM as shown on the phone after a heartbeat: never the full number. */
data class SimDisplay(val subscriptionId: Int, val label: String?, val last4: String)
data class SentSnapshot(val battery: Int?, val network: String, val sims: List<SimDisplay>?)

/** Last heartbeat outcome and what was sent, for the UI. Non-secret; cleared with the rest of [com.a42r.smsgateway.data.GatewayState] on unpair. */
class HeartbeatStore(private val kv: KeyValueStore, private val nowMs: () -> Long = { System.currentTimeMillis() }) {

    fun record(r: HeartbeatResult) {
        kv.put("hb_time", r.timeMs.toString()); kv.put("hb_kind", r.kind.name)
        if (r.http != null) kv.put("hb_http", r.http.toString()) else kv.remove("hb_http")
        if (r.kind == HeartbeatResult.Kind.Ok) kv.put("hb_ok_time", r.timeMs.toString())
    }

    /** Time of the last heartbeat the server accepted (the main screen's "last ping"); failures do not move it. */
    fun lastOkMs(): Long? = kv.get("hb_ok_time")?.toLongOrNull()

    fun lastResult(): HeartbeatResult? {
        val t = kv.get("hb_time")?.toLongOrNull() ?: return null
        val k = runCatching { HeartbeatResult.Kind.valueOf(kv.get("hb_kind").orEmpty()) }.getOrNull() ?: return null
        return HeartbeatResult(t, k, kv.get("hb_http")?.toIntOrNull())
    }

    /** Server clock minus phone clock at the last accepted heartbeat (server_time) or 401 (Date header); whole seconds. */
    fun saveClockSkew(ms: Long) { kv.put("hb_skew_ms", ms.toString()); kv.put("hb_skew_time", nowMs().toString()) }
    fun clockSkewMs(): Long? = kv.get("hb_skew_ms")?.toLongOrNull()
    /** The skew only if it was measured at or after [sinceMs] (one Ping and verify run judges its own answer). */
    fun clockSkewSince(sinceMs: Long): Long? = clockSkewMs()?.takeIf { (kv.get("hb_skew_time")?.toLongOrNull() ?: Long.MIN_VALUE) >= sinceMs }

    fun lastAttemptMs(): Long? = kv.get("hb_time")?.toLongOrNull()

    fun saveSent(p: HeartbeatPayload) {
        if (p.battery != null) kv.put("hb_battery", p.battery.toString()) else kv.remove("hb_battery")
        kv.put("hb_network", p.network)
        val sims = p.sims
        if (sims == null) return                                    // omitted in the request: keep the last known list
        kv.put("hb_sims", JsonArray(sims.map {
            JsonObject(mapOf("id" to JsonPrimitive(it.subscriptionId), "label" to (it.label?.let(::JsonPrimitive) ?: JsonNull), "last4" to JsonPrimitive(it.number.takeLast(4))))
        }).toString())
    }

    fun lastSent(): SentSnapshot? {
        val net = kv.get("hb_network") ?: return null
        val sims = kv.get("hb_sims")?.let {
            runCatching { Json.parseToJsonElement(it).jsonArray.map { e ->
                val o = e.jsonObject
                SimDisplay(o["id"]!!.jsonPrimitive.int, o["label"]?.takeIf { l -> l !is JsonNull }?.jsonPrimitive?.content, o["last4"]!!.jsonPrimitive.content)
            } }.getOrNull()
        }
        return SentSnapshot(kv.get("hb_battery")?.toIntOrNull(), net, sims)
    }

    /** Test aid: everything stored, to prove no full number is persisted. */
    fun dump(): String = kv.keys().joinToString { "$it=${kv.get(it)}" }
}
