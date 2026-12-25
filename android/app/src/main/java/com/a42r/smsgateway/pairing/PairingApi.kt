package com.a42r.smsgateway.pairing

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit

/** [mmsMaxBytes]: the SIM carrier's MMS size limit (`maxMessageSize` of its carrier config), null = unknown. Sent as `mms_max_bytes`. */
data class SimInfo(val subscriptionId: Int, val number: String, val label: String?, val mmsMaxBytes: Int? = null)

/** Exactly one of [token] (QR) / [code] (8-char one-time code) is set. */
data class RegisterRequest(
    val token: String?, val code: String?, val fcmToken: String, val devicePubkey: String,
    val signature: String, val name: String, val sims: List<SimInfo>, val model: String,
    /** See [HardwareId]; null = omit (the server then always inserts a new row). */
    val hardwareId: String? = null,
    /** Optional features (`mms_recv`, `mms_send`, see MmsCaps); empty = omitted. */
    val caps: List<String> = emptyList(),
)

data class RegisterResponse(
    val deviceId: String, val deviceAuth: String, val pushKeyB64: String,
    /** Masked account label (`account.display`), null when the server sent none. */
    val accountDisplay: String? = null,
    /** The server updated an existing row of this phone in place instead of adding a duplicate. */
    val repaired: Boolean = false,
)

interface PairingApi {
    suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse

    /** `GET <serverUrl>/api/v1/device/bootstrap` (public, TLS only): the raw JSON body {v, server_url, pk, fcm?}. */
    suspend fun bootstrap(serverUrl: String): String
}

class OkHttpPairingApi(
    private val client: OkHttpClient = defaultClient(),
    private val allowInsecure: Boolean = false,      // tests only (MockWebServer)
) : PairingApi {

    private fun baseOf(serverUrl: String): String {
        if (!allowInsecure) ServerUrl.parse(serverUrl)          // https, no userinfo/query/fragment/path
        else if (!serverUrl.startsWith("http")) throw PairingFailure(PairingError.InvalidServerUrl, "bad url")
        return serverUrl.trimEnd('/')
    }

    private fun Response.retryAfter(): Int? = header("Retry-After")?.trim()?.toIntOrNull()?.coerceIn(0, 86_400)

    override suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse = withContext(Dispatchers.IO) {
        val base = baseOf(serverUrl)
        val body = JsonObject(buildMap {
            request.token?.let { put("token", JsonPrimitive(it)) }
            request.code?.let { put("code", JsonPrimitive(it)) }
            put("fcm_token", JsonPrimitive(request.fcmToken))
            put("device_pubkey", JsonPrimitive(request.devicePubkey))
            put("signature", JsonPrimitive(request.signature))
            put("name", JsonPrimitive(request.name))
            put("model", JsonPrimitive(request.model))
            request.hardwareId?.let { put("hardware_id", JsonPrimitive(it)) }
            if (request.caps.isNotEmpty()) put("caps", JsonArray(request.caps.map { JsonPrimitive(it) }))
            put("sims", JsonArray(request.sims.map {
                JsonObject(buildMap {
                    put("subscription_id", JsonPrimitive(it.subscriptionId))
                    put("number", JsonPrimitive(it.number))
                    it.label?.let { l -> put("label", JsonPrimitive(l)) }
                    it.mmsMaxBytes?.let { n -> put("mms_max_bytes", JsonPrimitive(n)) }
                })
            }))
        }).toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder().url("$base/api/v1/device/register").post(body).build()
        try {
            client.newCall(req).execute().use { resp ->
                val text = resp.body?.string().orEmpty()
                val serverMsg = runCatching { Json.parseToJsonElement(text).jsonObject["error"]?.jsonPrimitive?.content }.getOrNull()
                when (resp.code) {
                    200, 201 -> {
                        val o = try { Json.parseToJsonElement(text).jsonObject } catch (e: Exception) {
                            throw PairingFailure(PairingError.Server, "Malformed server response", e)
                        }
                        fun f(k: String) = o[k]?.jsonPrimitive?.content ?: throw PairingFailure(PairingError.Server, "Server response missing $k")
                        RegisterResponse(f("device_id"), f("device_auth"), f("push_key_b64"),
                            AccountDisplay.clean(((o["account"] as? JsonObject)?.get("display") as? JsonPrimitive)?.takeIf { it.isString }?.content),
                            (o["repaired"] as? JsonPrimitive)?.let { !it.isString && it.content == "true" } ?: false)
                    }
                    404 -> throw PairingFailure(PairingError.UnknownCode, serverMsg ?: "Unknown pairing code")
                    410 -> throw PairingFailure(PairingError.CodeUsedOrExpired, serverMsg ?: "Pairing code used or expired")
                    422 -> throw PairingFailure(PairingError.Server, serverMsg ?: "The server rejected the request")
                    400 -> throw PairingFailure(PairingError.BadSignature, serverMsg ?: "Server rejected the request")
                    429 -> throw PairingFailure(PairingError.RateLimited, "Too many attempts", retryAfterS = resp.retryAfter())
                    else -> throw PairingFailure(PairingError.Server, "Server error ${resp.code}")
                }
            }
        } catch (e: IOException) {
            throw PairingFailure(PairingError.Network, "Cannot reach the server", e)
        }
    }

    override suspend fun bootstrap(serverUrl: String): String = withContext(Dispatchers.IO) {
        val base = baseOf(serverUrl)
        val req = Request.Builder().url("$base/api/v1/device/bootstrap").get().build()
        try {
            client.newCall(req).execute().use { resp ->
                when (resp.code) {
                    200 -> {
                        val src = resp.body!!.source()
                        src.request(MAX_BODY + 1)
                        if (src.buffer.size > MAX_BODY) throw PairingFailure(PairingError.Server, "The server's answer is too large")
                        src.readUtf8()
                    }
                    429 -> throw PairingFailure(PairingError.RateLimited, "Too many attempts", retryAfterS = resp.retryAfter())
                    404 -> throw PairingFailure(PairingError.Server, "This server does not support pairing by code (no bootstrap endpoint)")
                    503 -> throw PairingFailure(PairingError.Server, "The server is not ready yet (no signing key)")
                    else -> throw PairingFailure(PairingError.Server, "Server error ${resp.code}")
                }
            }
        } catch (e: IOException) {
            throw PairingFailure(PairingError.Network, "Cannot reach the server", e)
        }
    }

    companion object {
        private const val MAX_BODY = 64 * 1024L
        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .followRedirects(false).followSslRedirects(false)
            .connectTimeout(15, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).build()
    }
}
