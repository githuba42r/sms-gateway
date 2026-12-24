package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.fcm.FcmOptions
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

enum class PairingError {
    InvalidPayload, Expired, NoFcmOptions,
    /** 404 */ UnknownCode,
    /** 410 */ CodeUsedOrExpired,
    /** 400 */ BadSignature,
    Network, Server, FcmFailed, KeyFailed, NoPlayServices,
    /** The server address is malformed or unsafe (not https, userinfo, query, ...). Raised before any key or token is made. */
    InvalidServerUrl,
    /** 429: [PairingFailure.retryAfterS] carries Retry-After when the server sent it. */
    RateLimited,
    /** Registered on the server but the pairing could not be stored on the phone (orphan device on the server). */
    SaveFailed,
    /** Secure storage cannot be opened right now (transient Keystore error, user not unlocked yet): nothing was changed. */
    StorageUnavailable,
}

class PairingFailure(val error: PairingError, message: String, cause: Throwable? = null, val retryAfterS: Int? = null) : Exception(message, cause)

/** QR payload (server smsgw/pairing.py): {v, server_url, pk, token, expires, fcm?}. */
data class PairingPayload(
    val version: Int,
    val serverUrl: String,
    val serverPublicKeyPem: String,
    /** null for the host + code flow (the one-time code is the proof). */
    val token: String?,
    val expires: Long?,
    val fcm: FcmOptions?,
) {
    companion object {
        /** Public bootstrap document of `GET /api/v1/device/bootstrap`: {v, server_url, pk, fcm?}. [typedHost] is what the user typed. */
        fun parseBootstrap(json: String, typedHost: okhttp3.HttpUrl): PairingPayload {
            fun bad(msg: String): Nothing = throw PairingFailure(PairingError.InvalidPayload, msg)
            val o: JsonObject = try { Json.parseToJsonElement(json.trim()).jsonObject } catch (e: Exception) { bad("The server's answer is not a pairing document") }
            val v = o["v"]?.jsonPrimitive?.longOrNull?.toInt() ?: bad("Missing field v")
            if (v != 1) bad("Unsupported pairing version $v")
            fun str(k: String, from: JsonObject = o): String =
                (from[k] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.contentOrNull?.takeIf { it.isNotBlank() } ?: bad("Missing field $k")
            val url = ServerUrl.parse(str("server_url"))
            if (ServerUrl.hostLabel(url) != ServerUrl.hostLabel(typedHost))
                throw PairingFailure(PairingError.InvalidServerUrl, "The server at ${ServerUrl.hostLabel(typedHost)} says its address is ${ServerUrl.hostLabel(url)}. Enter that host instead.")
            val fcm = (o["fcm"] as? JsonObject)?.let { FcmOptions(str("projectId", it), str("applicationId", it), str("apiKey", it), str("gcmSenderId", it)) }
            return PairingPayload(1, ServerUrl.normalized(url), str("pk"), null, null, fcm)
        }

        fun parse(json: String, nowSeconds: Long = System.currentTimeMillis() / 1000): PairingPayload {
            fun bad(msg: String): Nothing = throw PairingFailure(PairingError.InvalidPayload, msg)
            val o: JsonObject = try { Json.parseToJsonElement(json.trim()).jsonObject } catch (e: Exception) { bad("Not a pairing code") }
            fun str(k: String, from: JsonObject = o): String =
                (from[k] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: bad("Missing field $k")
            val v = o["v"]?.jsonPrimitive?.longOrNull?.toInt() ?: bad("Missing field v")
            if (v != 1) bad("Unsupported pairing version $v")
            val url = ServerUrl.normalized(ServerUrl.parse(str("server_url")))
            val pk = str("pk")
            val token = str("token")
            val expires = o["expires"]?.jsonPrimitive?.longOrNull ?: bad("Missing field expires")
            val fcm = (o["fcm"] as? JsonObject)?.let {
                FcmOptions(str("projectId", it), str("applicationId", it), str("apiKey", it), str("gcmSenderId", it))
            }
            if (o.containsKey("fcm") && fcm == null && o["fcm"] !is kotlinx.serialization.json.JsonNull) bad("Invalid fcm block")
            if (expires <= nowSeconds) throw PairingFailure(PairingError.Expired, "Pairing code has expired")
            return PairingPayload(v, url, pk, token, expires, fcm)
        }
    }
}
