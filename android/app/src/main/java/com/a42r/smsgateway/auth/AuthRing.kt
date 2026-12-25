package com.a42r.smsgateway.auth

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull

/**
 * One phone sign-in request as the `auth` doorbell (or the signed `GET /api/v1/device/auth/...` view) delivered it
 * (docs/superpowers/specs/2026-12-25-phone-auth-design.md D12, §3.2, §3.5, §5.1). Everything the approval screen and the decision
 * need. Secret-ish: [n], [st], [aid] and [m] are never logged and never shown on the lock screen.
 *
 * [ts] and [exp] are epoch seconds (server clock). [m] is the expected mobile (E.164) or null. [pushId] is null for a request that
 * came from the device GET instead of a push.
 */
data class AuthRing(
    val rid: String, val ts: Long, val aid: String, val n: Int, val st: String, val exp: Long, val m: String?,
    val pushId: String? = null,
)

/** Result of validating a ring. [reason] is a stable code (never contains a field value). */
sealed interface AuthParse {
    data class Ok(val ring: AuthRing) : AuthParse
    data class Bad(val reason: String) : AuthParse
}

/**
 * Strict field checks of §5.1: `rid`/`st` base64url 22-43, `n` an integer 10-99, `exp` > now and <= now + 300 s, `ts` a positive
 * integer not after `exp`, `aid` the paired account id (from `GET /device/account`, cached), `m` null or E.164. Anything else is
 * dropped. Pure: the caller passes the clock and the paired account id.
 */
object AuthRingParser {
    val ID = Regex("^[A-Za-z0-9_-]{22,43}$")
    private val E164 = Regex("^\\+[1-9][0-9]{6,14}$")
    const val MAX_AHEAD_S = 300L
    const val N_MIN = 10
    const val N_MAX = 99

    /** The decrypted `auth` doorbell JSON (keys `rid`, `ts`, `aid`, `n`, `st`, `exp`, `m`, `push_id`). */
    fun fromPush(o: JsonObject, nowS: Long, pairedAccountId: String?): AuthParse =
        validate(o["rid"], o["ts"], o["aid"], o["n"], o["st"], o["exp"], o["m"], (o["push_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content, nowS, pairedAccountId)

    /** One `GET /api/v1/device/auth/{rid}` / `.../pending` view (keys `request_id`, `ts`, `account_id`, `n`, `st`, `exp`, `m`). */
    fun fromView(o: JsonObject, nowS: Long, pairedAccountId: String?): AuthParse =
        validate(o["request_id"], o["ts"], o["account_id"], o["n"], o["st"], o["exp"], o["m"], null, nowS, pairedAccountId)

    private fun validate(rid: Any?, ts: Any?, aid: Any?, n: Any?, st: Any?, exp: Any?, m: Any?, pushId: String?, nowS: Long, paired: String?): AuthParse {
        val ridS = str(rid)?.takeIf { ID.matches(it) } ?: return AuthParse.Bad("rid")
        val stS = str(st)?.takeIf { ID.matches(it) } ?: return AuthParse.Bad("st")
        val nI = int(n)?.takeIf { it in N_MIN..N_MAX } ?: return AuthParse.Bad("n")
        val expL = int(exp) ?: return AuthParse.Bad("exp")
        val tsL = int(ts)?.takeIf { it in 1..expL } ?: return AuthParse.Bad("ts")
        val aidS = str(aid)?.takeIf { it.isNotEmpty() && it.length <= 128 && it.none { c -> c.isISOControl() } } ?: return AuthParse.Bad("aid")
        val mS: String? = when (m) {
            null, JsonNull -> null
            else -> str(m)?.takeIf { E164.matches(it) } ?: return AuthParse.Bad("m")
        }
        if (expL <= nowS) return AuthParse.Bad("expired")
        if (expL > nowS + MAX_AHEAD_S) return AuthParse.Bad("exp_too_far")
        if (paired == null) return AuthParse.Bad("account_unknown")
        if (aidS != paired) return AuthParse.Bad("foreign_account")
        return AuthParse.Ok(AuthRing(ridS, tsL, aidS, nI.toInt(), stS, expL, mS, pushId))
    }

    /** `auth_resolved` carries the request id only. */
    fun resolvedRid(o: JsonObject): String? = str(o["rid"])?.takeIf { ID.matches(it) }

    private fun str(v: Any?): String? = (v as? JsonPrimitive)?.takeIf { it.isString }?.content
    /** A JSON integer (not a string, not a fraction, not a boolean). */
    private fun int(v: Any?): Long? = (v as? JsonPrimitive)?.takeIf { !it.isString && it.content.matches(Regex("^-?[0-9]{1,15}$")) }?.longOrNull
}
