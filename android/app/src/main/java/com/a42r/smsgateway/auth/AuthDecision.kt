package com.a42r.smsgateway.auth

import com.a42r.smsgateway.device.DeviceAuthHeaders
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** What the phone answers: approve with the tapped number, or deny (`declined` = Deny, `not_me` = It wasn't me). */
sealed interface AuthChoice {
    data class Approve(val chosen: Int, val uv: Boolean) : AuthChoice
    data class Deny(val reason: String) : AuthChoice { init { require(reason == DECLINED || reason == NOT_ME) } }

    companion object { const val DECLINED = "declined"; const val NOT_ME = "not_me" }
}

/**
 * The body and signed string of `POST /api/v1/device/auth/{rid}/decision` (D14, §3.2). The body is compact JSON with SORTED keys
 * (the same canonical form as the doorbell plaintext), so it is byte-for-byte reproducible for the contract vectors:
 * `{"account_id","chosen_number","decided_ts","decision","mobile","reason"?,"state","uv"}`. A deny sends `chosen_number: null` and
 * `uv: false` (Deny never asks for the fingerprint). The signature is the standard device one, METHOD|path|sha256hex(body)|ts.
 */
object AuthDecisionBody {
    fun path(rid: String): String { require(AuthRingParser.ID.matches(rid)); return "/api/v1/device/auth/$rid/decision" }

    fun json(a: AuthRing, choice: AuthChoice, decidedTs: Long): ByteArray {
        val m = sortedMapOf<String, kotlinx.serialization.json.JsonElement>(
            "account_id" to JsonPrimitive(a.aid),
            "decided_ts" to JsonPrimitive(decidedTs),
            "mobile" to (a.m?.let { JsonPrimitive(it) } ?: JsonNull),
            "state" to JsonPrimitive(a.st),
        )
        when (choice) {
            is AuthChoice.Approve -> { m["decision"] = JsonPrimitive("approve"); m["chosen_number"] = JsonPrimitive(choice.chosen); m["uv"] = JsonPrimitive(choice.uv) }
            is AuthChoice.Deny -> { m["decision"] = JsonPrimitive("deny"); m["chosen_number"] = JsonNull; m["uv"] = JsonPrimitive(false); m["reason"] = JsonPrimitive(choice.reason) }
        }
        return JsonObject(m).toString().toByteArray(Charsets.UTF_8)
    }

    fun signedString(rid: String, body: ByteArray, ts: Long): String = DeviceAuthHeaders.message("POST", path(rid), body, ts)
}

/** The server's answer to the decision POST. 401 is not here: it goes through the shared device-gone handler (it throws). */
sealed interface AuthDecisionOutcome {
    /** 200: `approved` or `denied`. */
    data class Ok(val status: String) : AuthDecisionOutcome
    /** 409 `already_decided` (another phone or an earlier answer won) or `expired`; 410 is treated as expired. */
    data class Conflict(val code: String?) : AuthDecisionOutcome
    /** 404: not this account's request, not a target, or gone. */
    object NotFound : AuthDecisionOutcome
    /** 422 `bad_decision | bad_state | bad_mobile | bad_ts`. */
    data class Invalid(val code: String?) : AuthDecisionOutcome
    data class RateLimited(val retryAfterS: Long?) : AuthDecisionOutcome
    /** No connection, timeout or 5xx: retried while the screen is open and the request is not expired. */
    data class RetryLater(val http: Int?) : AuthDecisionOutcome
}

/** Requester details from the optional signed GET (§5.2). Display strings, already cleaned. */
data class AuthRequester(val client: String?, val label: String?, val ip: String?, val ua: String?)

sealed interface AuthViewOutcome {
    data class Ok(val status: String, val requester: AuthRequester) : AuthViewOutcome
    object NotFound : AuthViewOutcome
    data class Failed(val code: String) : AuthViewOutcome
}

sealed interface AuthPendingOutcome {
    /** The raw view objects; the caller validates each one with [AuthRingParser.fromView]. */
    data class Ok(val views: List<JsonObject>) : AuthPendingOutcome
    data class Failed(val code: String) : AuthPendingOutcome
}

/** Cleans the requester strings of a view: no control characters, bounded length; anything else is dropped. */
object AuthViewText {
    fun clean(s: String?, max: Int): String? = s?.trim()?.takeIf { it.isNotEmpty() && it.length <= max && it.none { c -> c.isISOControl() } }
    private val IP = Regex("^[0-9A-Fa-f:.]{2,45}$")
    fun ip(s: String?): String? = clean(s, 45)?.takeIf { IP.matches(it) }
    private val LABEL = Regex("^[A-Za-z0-9 ._()-]{1,40}$")
    fun label(s: String?): String? = clean(s, 40)?.takeIf { LABEL.matches(it) }
    fun client(s: String?): String? = s?.takeIf { it == "web" || it == "extension" }

    fun requester(o: JsonObject): AuthRequester {
        fun str(v: Any?) = (v as? JsonPrimitive)?.takeIf { it.isString }?.content
        val req = o["requester"] as? JsonObject
        return AuthRequester(client(str(o["client"])), label(str(o["label"])), ip(str(req?.get("ip"))), clean(str(req?.get("ua")), 80))
    }
}
