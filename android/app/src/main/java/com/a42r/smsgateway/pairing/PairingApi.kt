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
import java.io.IOException
import java.util.concurrent.TimeUnit

data class SimInfo(val subscriptionId: Int, val number: String, val label: String?)

/** Exactly one of [token] (QR) / [code] (8-char one-time code) is set. */
data class RegisterRequest(
    val token: String?, val code: String?, val fcmToken: String, val devicePubkey: String,
    val signature: String, val name: String, val sims: List<SimInfo>, val model: String,
)

data class RegisterResponse(val deviceId: String, val deviceAuth: String, val pushKeyB64: String)

interface PairingApi {
    suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse
}

class OkHttpPairingApi(
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).build(),
) : PairingApi {

    override suspend fun register(serverUrl: String, request: RegisterRequest): RegisterResponse = withContext(Dispatchers.IO) {
        val body = JsonObject(buildMap {
            request.token?.let { put("token", JsonPrimitive(it)) }
            request.code?.let { put("code", JsonPrimitive(it)) }
            put("fcm_token", JsonPrimitive(request.fcmToken))
            put("device_pubkey", JsonPrimitive(request.devicePubkey))
            put("signature", JsonPrimitive(request.signature))
            put("name", JsonPrimitive(request.name))
            put("model", JsonPrimitive(request.model))
            put("sims", JsonArray(request.sims.map {
                JsonObject(buildMap {
                    put("subscription_id", JsonPrimitive(it.subscriptionId))
                    put("number", JsonPrimitive(it.number))
                    it.label?.let { l -> put("label", JsonPrimitive(l)) }
                })
            }))
        }).toString().toRequestBody("application/json".toMediaType())
        val req = Request.Builder().url(serverUrl.trimEnd('/') + "/api/v1/device/register").post(body).build()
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
                        RegisterResponse(f("device_id"), f("device_auth"), f("push_key_b64"))
                    }
                    404 -> throw PairingFailure(PairingError.UnknownCode, serverMsg ?: "Unknown pairing code")
                    410 -> throw PairingFailure(PairingError.CodeUsedOrExpired, serverMsg ?: "Pairing code used or expired")
                    400 -> throw PairingFailure(PairingError.BadSignature, serverMsg ?: "Server rejected the request")
                    else -> throw PairingFailure(PairingError.Server, "Server error ${resp.code}")
                }
            }
        } catch (e: IOException) {
            throw PairingFailure(PairingError.Network, "Cannot reach the server", e)
        }
    }
}
