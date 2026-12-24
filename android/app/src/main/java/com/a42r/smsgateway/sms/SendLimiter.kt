package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.KeyValueStore
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

/** User-configurable on the phone, never by the server. */
data class LimitConfig(
    val perHour: Int = 60,
    val perDay: Int = 300,
    /** Refuse premium / shared-cost number prefixes ([SendLimiter] list, res/raw/premium_prefixes.txt). */
    val premiumDeny: Boolean = true,
    /** "Only numbers in my SIM's country". */
    val simCountryOnly: Boolean = false,
)

sealed interface LimitVerdict {
    object Allowed : LimitVerdict
    /** [detail]: parts | premium | country | country_unknown | hour | day | store. Always reported to the server as `limit_exceeded`. */
    data class Denied(val detail: String) : LimitVerdict
}

data class LimitUsage(val hour: Int, val day: Int)

/**
 * Phone-local blast limits (the server cannot change them): sliding 1 h / 24 h send counters, max parts per message,
 * premium-prefix deny list, optional SIM-country allow-list. State lives in a (encrypted) [KeyValueStore]. A denied attempt consumes
 * nothing; if the counter cannot be written the send is refused (fail closed).
 */
class SendLimiter(
    private val kv: KeyValueStore,
    private val premiumPrefixes: List<String>,
    private val callingCodes: Map<String, String>,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    private val lock = Any()
    private val ser = ListSerializer(Long.serializer())

    var config: LimitConfig
        get() = LimitConfig(
            perHour = kv.get(K_HOUR)?.toIntOrNull()?.coerceIn(1, MAX_PER_HOUR_SETTING) ?: 60,
            perDay = kv.get(K_DAY)?.toIntOrNull()?.coerceIn(1, MAX_PER_DAY_SETTING) ?: 300,
            premiumDeny = kv.get(K_PREMIUM) != "0",
            simCountryOnly = kv.get(K_COUNTRY) == "1",
        )
        set(c) { saveConfig(c) }

    /** True only if every setting was written (the UI says so otherwise). */
    fun saveConfig(c: LimitConfig): Boolean = synchronized(lock) {
        listOf(
            kv.put(K_HOUR, c.perHour.coerceIn(1, MAX_PER_HOUR_SETTING).toString()),
            kv.put(K_DAY, c.perDay.coerceIn(1, MAX_PER_DAY_SETTING).toString()),
            kv.put(K_PREMIUM, if (c.premiumDeny) "1" else "0"),
            kv.put(K_COUNTRY, if (c.simCountryOnly) "1" else "0"),
        ).all { it }
    }

    /** False while the encrypted limits store cannot be opened: every send is refused ("store") until it can. */
    val available: Boolean get() = kv.available

    fun usage(): LimitUsage = synchronized(lock) { val t = nowS(); val s = sends(t); LimitUsage(s.count { it > t - HOUR }, s.size) }

    /** Check every limit for a message of [parts] parts to [to] and, if allowed, count it. [simCountryIso] is the sending SIM's country. */
    fun reserve(to: String, parts: Int, simCountryIso: String?): LimitVerdict = synchronized(lock) {
        val c = config
        if (parts > MAX_PARTS) return LimitVerdict.Denied("parts")
        if (c.premiumDeny && premiumPrefixes.any { to.startsWith(it) }) return LimitVerdict.Denied("premium")
        if (c.simCountryOnly) {
            val code = simCountryIso?.uppercase()?.let { callingCodes[it] } ?: return LimitVerdict.Denied("country_unknown")
            if (!to.startsWith("+$code")) return LimitVerdict.Denied("country")
        }
        val t = nowS()
        val s = sends(t)
        if (s.count { it > t - HOUR } >= c.perHour) return LimitVerdict.Denied("hour")
        if (s.size >= c.perDay) return LimitVerdict.Denied("day")
        if (!kv.put(K_SENDS, Json.encodeToString(ser, s + t))) return LimitVerdict.Denied("store")
        LimitVerdict.Allowed
    }

    private fun sends(t: Long): List<Long> =
        (kv.get(K_SENDS)?.let { runCatching { Json.decodeFromString(ser, it) }.getOrNull() } ?: emptyList()).filter { it > t - DAY }

    companion object {
        const val MAX_PARTS = 12
        const val MAX_PER_HOUR_SETTING = 1000
        const val MAX_PER_DAY_SETTING = 5000
        private const val HOUR = 3600L; private const val DAY = 86_400L
        private const val K_HOUR = "cfg.hour"; private const val K_DAY = "cfg.day"; private const val K_PREMIUM = "cfg.premium"; private const val K_COUNTRY = "cfg.country"
        private const val K_SENDS = "sends"

        /** One E.164 prefix per line (`+1 900   # comment`); spaces and comments are ignored. */
        fun parsePrefixes(text: String): List<String> = text.lines()
            .map { it.substringBefore('#').filter { c -> !c.isWhitespace() } }.filter { Regex("\\+[0-9]+").matches(it) }

        /** `AU 61` per line: ISO-3166 alpha-2 and the country calling code. */
        fun parseCallingCodes(text: String): Map<String, String> = text.lines()
            .map { it.substringBefore('#').trim().split(Regex("\\s+")) }.filter { it.size == 2 && it[0].length == 2 && it[1].all(Char::isDigit) }
            .associate { it[0].uppercase() to it[1] }
    }
}
