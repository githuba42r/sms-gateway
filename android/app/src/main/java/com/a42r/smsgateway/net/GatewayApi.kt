package com.a42r.smsgateway.net

import android.util.Log
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.device.DeviceAuthHeaders
import com.a42r.smsgateway.device.DeviceSigner
import com.a42r.smsgateway.pairing.AccountDisplay
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.intOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.util.concurrent.TimeUnit

/** A leased send job from a manifest whose server signature has been verified. Contains the message: never log it. */
data class SignedJob(
    val jobId: String, val to: String, val text: String,
    val simSubscriptionId: Int?, val leaseExpires: Long, val challenge: String,
    /** Server time (epoch s) from the pull response's `Date` header, null if absent. See [com.a42r.smsgateway.sms.LeaseClock]. */
    val serverDateS: Long? = null,
    /** `elapsedRealtime` (ms) when that response arrived. */
    val receivedAtMs: Long = 0,
    /** `sms` (manifest without `kind`) or `mms`. An MMS job's [text] may be empty. */
    val kind: String = "sms",
    /** MMS only: the subject (message content, never log it), null = none. */
    val subject: String? = null,
    /** MMS only: the attachments to fetch, each bound to its SHA-256 by the signed manifest. */
    val attachments: List<com.a42r.smsgateway.mms.MmsAttachmentRef> = emptyList(),
)

data class Segments(val total: Int, val sent: Int, val delivered: Int, val failed: Int)

sealed interface ReportOutcome {
    object Accepted : ReportOutcome
    /** The server answered definitively (400/403/404/409/422): do not retry. */
    data class Rejected(val http: Int) : ReportOutcome
    /** 5xx / network: retry later with the same state. */
    object RetryLater : ReportOutcome
}

open class PairingInvalidException : Exception("pairing_invalid")
/** The server answered 401 device_unknown / device_revoked over the validated connection and the local pairing was wiped. */
class DeviceRemovedException : PairingInvalidException()

/** Called (once per call that saw it) when the server says this phone no longer exists; wipes the pairing if [deviceId] is still the paired one. */
fun interface DeviceGoneHandler { suspend fun onDeviceGone(deviceId: String) }
class ManifestSignatureException(val why: String) : Exception(why)
class GatewayIoException(why: String, cause: Throwable? = null) : Exception(why, cause)
class NotPairedException : Exception("not_paired")
class InsecureServerException : Exception("server_url_not_https")

sealed interface TokenUpdateOutcome {
    object Ok : TokenUpdateOutcome
    /** Definitive refusal (400/422...): do not retry the same token. */
    data class Rejected(val http: Int) : TokenUpdateOutcome
    /** 429 / 5xx / network: retry later. */
    object RetryLater : TokenUpdateOutcome
}

sealed interface HeartbeatOutcome {
    /** 2xx. The echoed values are informational only: the phone owns its interval. */
    data class Ok(val serverTime: Long?, val serverIntervalS: Int?, val contactsChangesPending: Boolean = false) : HeartbeatOutcome
    data class RateLimited(val retryAfterS: Long?) : HeartbeatOutcome
    /** 400/403/404/409/422 and other definitive client errors: do not retry. */
    data class Rejected(val http: Int) : HeartbeatOutcome
    /** 5xx or network ([http] null): retry with backoff. */
    data class RetryLater(val http: Int?) : HeartbeatOutcome
}

/** One contacts page, as the server answered (docs/api.md). */
sealed interface ContactsPageOutcome {
    object Ok : ContactsPageOutcome
    /** 429: wait [retryAfterS] (null = header absent) before restarting. */
    data class RateLimited(val retryAfterS: Long?) : ContactsPageOutcome
    /** 409 `sync_superseded`: another snapshot of this device took over; restart with a fresh sync_id. */
    object Superseded : ContactsPageOutcome
    /** 400/403/404/409(other)/413/422 ...: do not retry. */
    data class Rejected(val http: Int) : ContactsPageOutcome
    /** 5xx or network ([http] null). */
    data class RetryLater(val http: Int?) : ContactsPageOutcome
}

/** `GET /api/v1/device/contacts/changes` (Task 59). The page holds personal data: never logged. */
sealed interface ContactChangesOutcome {
    data class Ok(val page: com.a42r.smsgateway.contacts.ContactChangesPage) : ContactChangesOutcome
    data class RateLimited(val retryAfterS: Long?) : ContactChangesOutcome
    data class Rejected(val http: Int) : ContactChangesOutcome
    data class RetryLater(val http: Int?) : ContactChangesOutcome
}

/** `POST /api/v1/device/contacts/changes/result`. */
sealed interface ContactResultsOutcome {
    object Ok : ContactResultsOutcome
    data class RateLimited(val retryAfterS: Long?) : ContactResultsOutcome
    /** 4xx (e.g. 422 `bad_results`): retrying the same body cannot help. */
    data class Rejected(val http: Int) : ContactResultsOutcome
    data class RetryLater(val http: Int?) : ContactResultsOutcome
}

/** One message of a `POST /api/v1/device/messages` batch (docs/api.md). Message content: never log it. */
data class UploadItem(val deviceMsgId: String, val direction: String, val address: String, val body: String, val simSubscriptionId: Int?, val tsMs: Long)

/** The server's answer to one messages batch (all-or-nothing on the server). */
sealed interface MessagesOutcome {
    /** 2xx: the ids the server listed in `acked` (stored now or already stored). */
    data class Ok(val acked: List<String>) : MessagesOutcome
    /** 409 with the explicit code `duplicate`: the batch is already stored. A 409 without it is [Rejected] (the messages stay). */
    object Duplicate : MessagesOutcome
    /** 422: [index] is the offending message from `detail` "messages[i]" (null = the batch as a whole), [code] the error code. */
    data class Invalid(val index: Int?, val code: String?) : MessagesOutcome
    /** 413: send fewer at once. */
    object TooLarge : MessagesOutcome
    data class RateLimited(val retryAfterS: Long?) : MessagesOutcome
    /** Other 4xx: do not retry the same request now. */
    data class Rejected(val http: Int) : MessagesOutcome
    /** 5xx or network ([http] null). */
    data class RetryLater(val http: Int?) : MessagesOutcome
}

sealed interface CursorOutcome {
    /** The newest message time the server already has for this device (null = none). */
    data class Ok(val maxTsMs: Long?) : CursorOutcome
    data class RateLimited(val retryAfterS: Long?) : CursorOutcome
    data class Rejected(val http: Int) : CursorOutcome
    /** 5xx, network ([http] null), or an unreadable 2xx body. */
    data class RetryLater(val http: Int?) : CursorOutcome
}

/** `GET /api/v1/device/account`. [Failed.code] is a short code (`http_503`, `network`, `bad_body`), never account data. */
sealed interface AccountOutcome {
    data class Ok(val account: com.a42r.smsgateway.data.AccountInfo) : AccountOutcome
    data class Failed(val code: String) : AccountOutcome
}

interface GatewayApi {
    /** `POST /api/v1/device/heartbeat`. 401 throws [PairingInvalidException]. */
    suspend fun heartbeat(payload: com.a42r.smsgateway.heartbeat.HeartbeatPayload): HeartbeatOutcome

    /** `PUT /api/v1/device/fcm-token`. 401 throws [PairingInvalidException]. Idempotent on the server. */
    suspend fun updateFcmToken(token: String): TokenUpdateOutcome

    /** null = 204, nothing queued. */
    suspend fun pullJob(): SignedJob?
    suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome

    /** MMS jobs also report the MMSC's Message-ID (`mms_message_id`, at most 128 chars). Defaults to the plain report (SMS and fakes). */
    suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?, mmsMessageId: String?): ReportOutcome =
        report(jobId, state, segments, reason)

    /** `POST /api/v1/device/contacts`, one page of a snapshot. Personal data: never logged. 401 throws [PairingInvalidException]. */
    suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<com.a42r.smsgateway.contacts.Contact>): ContactsPageOutcome
    /** `POST /api/v1/device/messages`, at most 100 items. Message content: never logged. 401 throws [PairingInvalidException]. */
    /** `GET /api/v1/device/contacts/changes` (Task 59): the web edits waiting for this phone. 401 throws like every signed call. */
    suspend fun fetchContactChanges(limit: Int, cursor: String?): ContactChangesOutcome = ContactChangesOutcome.RetryLater(null)
    /** `POST /api/v1/device/contacts/changes/result`: one entry per change handled (at most 100). */
    suspend fun postContactChangeResults(results: List<com.a42r.smsgateway.contacts.ContactChangeResult>): ContactResultsOutcome = ContactResultsOutcome.RetryLater(null)

    suspend fun uploadMessages(items: List<UploadItem>): MessagesOutcome

    /** `GET /api/v1/device/sync-cursor`. 401 throws [PairingInvalidException]. */
    suspend fun syncCursor(): CursorOutcome

    /** `GET /api/v1/device/account`: the device's own owner, unmasked. Personal data: never logged. 401 throws [PairingInvalidException]. */
    suspend fun account(): AccountOutcome

    // ---- phone sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §3.2). 401 throws like every signed call. ----
    /** `GET /api/v1/device/auth/pending`: requests that target this phone (app open/resume covers a missed notification). */
    suspend fun authPending(): com.a42r.smsgateway.auth.AuthPendingOutcome = com.a42r.smsgateway.auth.AuthPendingOutcome.Failed("unsupported")
    /** `GET /api/v1/device/auth/{rid}`: optional enrichment (requester IP/browser) and "still pending?". */
    suspend fun authView(rid: String): com.a42r.smsgateway.auth.AuthViewOutcome = com.a42r.smsgateway.auth.AuthViewOutcome.Failed("unsupported")
    /** `POST /api/v1/device/auth/{rid}/decision` with the exact [body] that is signed. */
    suspend fun authDecision(rid: String, body: ByteArray): com.a42r.smsgateway.auth.AuthDecisionOutcome =
        com.a42r.smsgateway.auth.AuthDecisionOutcome.RetryLater(null)
}

class OkHttpGatewayApi(
    private val store: PairingStore,
    private val signer: DeviceSigner,
    private val state: GatewayState,
    private val client: OkHttpClient = defaultClient(),
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
    private val allowInsecure: Boolean = false,      // tests only (MockWebServer)
    private val elapsedMs: () -> Long = { android.os.SystemClock.elapsedRealtime() },
    private val deviceGone: DeviceGoneHandler = DeviceGoneHandler {},
    private val onServerClock: (skewMs: Long) -> Unit = {},
) : GatewayApi, com.a42r.smsgateway.mms.MmsApi {

    override suspend fun pullJob(): SignedJob? = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = call(pairing.serverUrl, pairing.deviceAuth, "POST", PULL_PATH, ByteArray(0))
        resp.use {
            when (it.code) {
                204 -> null
                200 -> {
                    val receivedAt = elapsedMs()
                    val serverDate = it.headers.getDate("Date")?.time?.div(1000)
                    val len = it.body?.contentLength() ?: -1
                    if (len > MAX_BODY) throw GatewayIoException("manifest_too_large")
                    // Chunked responses have no length: read through the source and stop one byte past the cap.
                    val body = try {
                        val src = it.body!!.source()
                        src.request(MAX_BODY + 1)
                        if (src.buffer.size > MAX_BODY) throw GatewayIoException("manifest_too_large")
                        src.readByteArray()
                    } catch (e: IOException) { throw GatewayIoException("io", e) }
                    verifyAndParse(pairing.serverPublicKeyPem, it.header("X-Manifest-Signature"), body)
                        .copy(serverDateS = serverDate, receivedAtMs = receivedAt)
                }
                401 -> unauthorized(it, pairing.deviceId)
                else -> throw GatewayIoException("http_${it.code}")
            }
        }
    }

    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?): ReportOutcome = report(jobId, state, segments, reason, null)

    override suspend fun report(jobId: String, state: String, segments: Segments?, reason: String?, mmsMessageId: String?): ReportOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        if (!JOB_ID.matches(jobId)) return@withContext ReportOutcome.Rejected(400)
        val body = JsonObject(buildMap {
            put("state", JsonPrimitive(state))
            segments?.let { s -> put("segments", JsonObject(mapOf(
                "total" to JsonPrimitive(s.total), "sent" to JsonPrimitive(s.sent),
                "delivered" to JsonPrimitive(s.delivered), "failed" to JsonPrimitive(s.failed)))) }
            reason?.let { put("reason", JsonPrimitive(it.take(200))) }
            mmsMessageId?.takeIf { it.isNotEmpty() }?.let { put("mms_message_id", JsonPrimitive(it.take(128))) }
        }).toString().toByteArray()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", "/api/v1/device/jobs/$jobId/report", body) }
        catch (e: GatewayIoException) { return@withContext ReportOutcome.RetryLater }
        resp.use {
            when (it.code) {
                200 -> ReportOutcome.Accepted
                401 -> unauthorized(it, pairing.deviceId)
                400, 403, 404, 409, 422 -> ReportOutcome.Rejected(it.code)
                else -> ReportOutcome.RetryLater
            }
        }
    }

    override suspend fun uploadContacts(syncId: String, seq: Int, final: Boolean, contacts: List<com.a42r.smsgateway.contacts.Contact>): ContactsPageOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val body = com.a42r.smsgateway.contacts.ContactsJson.page(syncId, seq, final, contacts)
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", CONTACTS_PATH, body) }
        catch (e: GatewayIoException) { return@withContext ContactsPageOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> ContactsPageOutcome.Ok
                it.code == 429 -> ContactsPageOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code == 409 && errorCode(it) == "sync_superseded" -> ContactsPageOutcome.Superseded
                // Any other 409 is the server's `conflict` (another upload of this device in flight): transient, retried.
                it.code == 409 || it.code >= 500 -> ContactsPageOutcome.RetryLater(it.code)
                else -> ContactsPageOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun fetchContactChanges(limit: Int, cursor: String?): ContactChangesOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val path = CONTACT_CHANGES_PATH + "?limit=${limit.coerceIn(1, 100)}" + (cursor?.let { "&cursor=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", path, ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext ContactChangesOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> {
                    // Capped: an oversized answer is not the server's (a page is at most 100 changes).
                    val text = try { it.peekBody(MAX_CHANGES_BODY + 1).string() } catch (e: Exception) { null }
                    val page = if (text == null || text.length > MAX_CHANGES_BODY) null else com.a42r.smsgateway.contacts.ContactChangesJson.parse(text)
                    if (page == null) ContactChangesOutcome.RetryLater(it.code) else ContactChangesOutcome.Ok(page)
                }
                it.code == 429 -> ContactChangesOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> ContactChangesOutcome.RetryLater(it.code)
                else -> ContactChangesOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun postContactChangeResults(results: List<com.a42r.smsgateway.contacts.ContactChangeResult>): ContactResultsOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", CONTACT_RESULTS_PATH, com.a42r.smsgateway.contacts.ContactChangesJson.results(results)) }
        catch (e: GatewayIoException) { return@withContext ContactResultsOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> ContactResultsOutcome.Ok
                it.code == 429 -> ContactResultsOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> ContactResultsOutcome.RetryLater(it.code)
                else -> ContactResultsOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun uploadMessages(items: List<UploadItem>): MessagesOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val body = messagesJson(items)
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", MESSAGES_PATH, body) }
        catch (e: GatewayIoException) { return@withContext MessagesOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> MessagesOutcome.Ok(ackedIds(it))
                it.code == 409 && errorCode(it) == "duplicate" -> MessagesOutcome.Duplicate
                it.code == 413 -> MessagesOutcome.TooLarge
                it.code == 422 -> errorObject(it).let { o -> MessagesOutcome.Invalid(o?.second?.let(::messageIndex), o?.first) }
                it.code == 429 -> MessagesOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> MessagesOutcome.RetryLater(it.code)
                else -> MessagesOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun syncCursor(): CursorOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", SYNC_CURSOR_PATH, ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext CursorOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> {
                    val v = try {
                        val text = it.peekBody(MAX_ERROR_BODY + 1).string()
                        if (text.length > MAX_ERROR_BODY) null else (Json.parseToJsonElement(text) as? JsonObject)?.get("max_ts_ms")
                    } catch (e: Exception) { null }
                    when {
                        v is JsonNull -> CursorOutcome.Ok(null)
                        v is JsonPrimitive && !v.isString && v.longOrNull != null -> CursorOutcome.Ok(v.longOrNull)
                        else -> CursorOutcome.RetryLater(it.code)
                    }
                }
                it.code == 429 -> CursorOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> CursorOutcome.RetryLater(it.code)
                else -> CursorOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun account(): AccountOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", ACCOUNT_PATH, ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext AccountOutcome.Failed("network") }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> parseAccount(it)?.let { a -> AccountOutcome.Ok(a) } ?: AccountOutcome.Failed("bad_body")
                else -> AccountOutcome.Failed("http_${it.code}")
            }
        }
    }

    override suspend fun authPending(): com.a42r.smsgateway.auth.AuthPendingOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", AUTH_PENDING_PATH, ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.auth.AuthPendingOutcome.Failed("network") }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> smallJson(it, MAX_AUTH_BODY)?.let { o ->
                    val list = (o["requests"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { v -> v as? JsonObject }?.take(MAX_AUTH_VIEWS)
                    list?.let { l -> com.a42r.smsgateway.auth.AuthPendingOutcome.Ok(l) }
                } ?: com.a42r.smsgateway.auth.AuthPendingOutcome.Failed("bad_body")
                else -> com.a42r.smsgateway.auth.AuthPendingOutcome.Failed("http_${it.code}")
            }
        }
    }

    override suspend fun authView(rid: String): com.a42r.smsgateway.auth.AuthViewOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        if (!com.a42r.smsgateway.auth.AuthRingParser.ID.matches(rid)) return@withContext com.a42r.smsgateway.auth.AuthViewOutcome.Failed("bad_rid")
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", "$AUTH_PATH/$rid", ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.auth.AuthViewOutcome.Failed("network") }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.code == 404 -> com.a42r.smsgateway.auth.AuthViewOutcome.NotFound
                it.isSuccessful -> smallJson(it, MAX_ERROR_BODY)?.let { o ->
                    (o["status"] as? JsonPrimitive)?.takeIf { p -> p.isString }?.content?.takeIf { s -> s.length <= 20 }?.let { status ->
                        com.a42r.smsgateway.auth.AuthViewOutcome.Ok(status, com.a42r.smsgateway.auth.AuthViewText.requester(o))
                    }
                } ?: com.a42r.smsgateway.auth.AuthViewOutcome.Failed("bad_body")
                else -> com.a42r.smsgateway.auth.AuthViewOutcome.Failed("http_${it.code}")
            }
        }
    }

    override suspend fun authDecision(rid: String, body: ByteArray): com.a42r.smsgateway.auth.AuthDecisionOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val path = com.a42r.smsgateway.auth.AuthDecisionBody.path(rid)
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", path, body) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.auth.AuthDecisionOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> ((smallJson(it, MAX_ERROR_BODY)?.get("status") as? JsonPrimitive)?.takeIf { p -> p.isString }?.content)
                    ?.takeIf { s -> s == "approved" || s == "denied" }
                    ?.let { s -> com.a42r.smsgateway.auth.AuthDecisionOutcome.Ok(s) } ?: com.a42r.smsgateway.auth.AuthDecisionOutcome.RetryLater(it.code)
                it.code == 409 -> com.a42r.smsgateway.auth.AuthDecisionOutcome.Conflict(errorCode(it))
                it.code == 410 -> com.a42r.smsgateway.auth.AuthDecisionOutcome.Conflict("expired")
                it.code == 404 -> com.a42r.smsgateway.auth.AuthDecisionOutcome.NotFound
                it.code == 422 || it.code == 400 -> com.a42r.smsgateway.auth.AuthDecisionOutcome.Invalid(errorCode(it))
                it.code == 429 -> com.a42r.smsgateway.auth.AuthDecisionOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                else -> com.a42r.smsgateway.auth.AuthDecisionOutcome.RetryLater(it.code)
            }
        }
    }

    private fun smallJson(resp: okhttp3.Response, max: Long): JsonObject? = try {
        val text = resp.peekBody(max + 1).string()
        if (text.length > max) null else Json.parseToJsonElement(text) as? JsonObject
    } catch (e: Exception) { null }

    /** Small capped body; `account_id` required; an email or username that is not a plausible label is dropped (not shown). */
    private fun parseAccount(resp: okhttp3.Response): com.a42r.smsgateway.data.AccountInfo? = try {
        val text = resp.peekBody(MAX_ERROR_BODY + 1).string()
        if (text.length > MAX_ERROR_BODY) null else (Json.parseToJsonElement(text) as? JsonObject)?.let { o ->
            fun s(k: String, max: Int) = (o[k] as? JsonPrimitive)?.takeIf { p -> p.isString }?.content
                ?.takeIf { v -> v.isNotBlank() && v.length <= max && v.none { c -> c.isISOControl() } }
            s("account_id", 128)?.let { id -> com.a42r.smsgateway.data.AccountInfo(id, s("email", 254)?.takeIf { '@' in it }, s("username", 120)) }
        }
    } catch (e: Exception) { null }

    /** `error` and `detail` of a small JSON error body. */
    private fun errorObject(resp: okhttp3.Response): Pair<String?, String?>? = try {
        val text = resp.peekBody(MAX_ERROR_BODY + 1).string()
        if (text.length > MAX_ERROR_BODY) null else (Json.parseToJsonElement(text) as? JsonObject)?.let { o ->
            fun s(k: String) = (o[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
            s("error") to s("detail")
        }
    } catch (e: Exception) { null }

    private fun ackedIds(resp: okhttp3.Response): List<String> = try {
        val text = resp.peekBody(MAX_ACK_BODY + 1).string()
        if (text.length > MAX_ACK_BODY) emptyList()
        else ((Json.parseToJsonElement(text) as? JsonObject)?.get("acked") as? kotlinx.serialization.json.JsonArray)
            ?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }.orEmpty()
    } catch (e: Exception) { emptyList() }

    private fun errorCode(resp: okhttp3.Response): String? = try {
        val text = resp.peekBody(MAX_ERROR_BODY + 1).string()
        if (text.length > MAX_ERROR_BODY) null else ((Json.parseToJsonElement(text) as? JsonObject)?.get("error") as? JsonPrimitive)?.takeIf { it.isString }?.content
    } catch (e: Exception) { null }

    override suspend fun updateFcmToken(token: String): TokenUpdateOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val body = JsonObject(mapOf("fcm_token" to JsonPrimitive(token))).toString().toByteArray()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "PUT", TOKEN_PATH, body) }
        catch (e: GatewayIoException) { return@withContext TokenUpdateOutcome.RetryLater }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> TokenUpdateOutcome.Ok
                it.code == 429 || it.code >= 500 -> TokenUpdateOutcome.RetryLater
                else -> TokenUpdateOutcome.Rejected(it.code)
            }
        }
    }

    override suspend fun heartbeat(payload: com.a42r.smsgateway.heartbeat.HeartbeatPayload): HeartbeatOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val body = JsonObject(buildMap {
            payload.battery?.let { put("battery", JsonPrimitive(it)) }
            put("network", JsonPrimitive(payload.network))
            put("app_version", JsonPrimitive(payload.appVersion))
            put("unrestricted_battery", JsonPrimitive(payload.unrestrictedBattery))
            put("interval_s", JsonPrimitive(payload.intervalS))
            payload.sims?.let { sims -> put("sims", kotlinx.serialization.json.JsonArray(sims.map(::simJson))) }
            put("caps", kotlinx.serialization.json.JsonArray(payload.caps.map { c -> JsonPrimitive(c) }))
        }).toString().toByteArray()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", HEARTBEAT_PATH, body) }
        catch (e: GatewayIoException) { return@withContext HeartbeatOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> {
                    // Capped like every other body: an oversized answer is ignored (still a success), never read into memory.
                    val o = try {
                        val text = it.peekBody(MAX_ERROR_BODY + 1).string()
                        if (text.length > MAX_ERROR_BODY) null else Json.parseToJsonElement(text).jsonObject
                    } catch (e: Exception) { null }
                    AccountDisplay.clean(((o?.get("account") as? JsonObject)?.get("display") as? JsonPrimitive)?.takeIf { p -> p.isString }?.content)
                        ?.let { d -> runCatching { store.updateAccountDisplay(pairing.deviceId, d) } }
                    HeartbeatOutcome.Ok(o?.get("server_time")?.jsonPrimitive?.longOrNull, o?.get("interval_s")?.jsonPrimitive?.intOrNull,
                        contactsChangesPending = (o?.get("contacts_changes_pending") as? JsonPrimitive)?.takeIf { p -> !p.isString }?.content == "true")
                }
                it.code == 429 -> HeartbeatOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> HeartbeatOutcome.RetryLater(it.code)
                else -> HeartbeatOutcome.Rejected(it.code)
            }
        }
    }

    /**
     * The ONE place a 401 is interpreted for every signed call. Only the exact JSON error codes `device_unknown` and `device_revoked`
     * (the response arrived over the paired server's validated https connection, redirects are never followed) mean "this phone was
     * removed": wipe. Everything else (generic 401, clock skew, bad signature, odd bodies) just marks the pairing invalid.
     */
    private suspend fun unauthorized(resp: okhttp3.Response, deviceId: String): Nothing {
        // A 401 may be clock skew: the Date header tells (docs/api.md, "Clock skew"); Ping and verify shows it.
        resp.headers.getDate("Date")?.let { d -> runCatching { onServerClock(d.time - now() * 1000) } }
        if (isDeviceGone(resp)) { deviceGone.onDeviceGone(deviceId); throw DeviceRemovedException() }
        markInvalid(); throw PairingInvalidException()
    }

    private fun isDeviceGone(resp: okhttp3.Response): Boolean { return try {
        val text = resp.peekBody(MAX_ERROR_BODY + 1).string()
        if (text.length > MAX_ERROR_BODY) return false           // a real error body is tiny: anything bigger is not the server's answer
        val o = Json.parseToJsonElement(text) as? JsonObject
        val code = (o?.get("error") as? JsonPrimitive)?.takeIf { it.isString }?.content
        code == "device_unknown" || code == "device_revoked"
    } catch (e: Exception) { false } }

    private fun markInvalid() { state.pairingInvalid = true; state.count("pairing_invalid") }

    private fun call(serverUrl: String, deviceAuth: String, method: String, path: String, body: ByteArray): okhttp3.Response {
        val base = serverUrl.trimEnd('/')
        if (!base.startsWith("https://") && !allowInsecure) throw InsecureServerException()
        val headers = try { DeviceAuthHeaders.build(deviceAuth, signer, method, path, body, now()) }
        catch (e: Exception) { throw GatewayIoException("sign_failed", e) }
        // GET carries no body (OkHttp refuses one); it is signed as the SHA-256 of the empty string, which is what the server hashes.
        val req = Request.Builder().url(base + path)
            .method(method, if (method == "GET") null else body.toRequestBody("application/json".toMediaType()))
            .apply { headers.forEach { (k, v) -> header(k, v) } }.build()
        val resp = try { client.newCall(req).execute() } catch (e: IOException) { throw GatewayIoException("io", e) }
        if (resp.isSuccessful && state.pairingInvalid) state.pairingInvalid = false      // any 2xx proves the server accepts this phone again
        return resp
    }

    private fun verifyAndParse(serverPem: String, sigB64: String?, body: ByteArray): SignedJob {
        fun bad(why: String): Nothing { state.count("manifest_bad_signature"); Log.w(TAG, "manifest discarded: $why"); throw ManifestSignatureException(why) }
        if (sigB64 == null) bad("missing_signature")
        val ok = try {
            val der = Base64.getMimeDecoder().decode(serverPem.lines().filter { !it.startsWith("-----") }.joinToString(""))
            val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(der))
            Signature.getInstance("SHA256withRSA").run { initVerify(key); update(body); verify(Base64.getDecoder().decode(sigB64)) }
        } catch (e: Exception) { false }
        if (!ok) bad("signature_mismatch")
        return try {
            val o = Json.parseToJsonElement(String(body, Charsets.UTF_8)).jsonObject
            fun s(k: String) = o[k]!!.jsonPrimitive.also { check(it.isString) }.content
            val sim = o["sim_subscription_id"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.int
            val kind = o["kind"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.also { check(it.isString) }?.content ?: "sms"
            check(kind == "sms" || kind == "mms")
            val subject = o["subject"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.also { check(it.isString) }?.content
            val attachments = (o["attachments"]?.takeIf { it !is JsonNull } as? kotlinx.serialization.json.JsonArray)?.map { e ->
                val a = e.jsonObject
                fun f(k: String) = a[k]!!.jsonPrimitive.also { p -> check(p.isString) }.content
                com.a42r.smsgateway.mms.MmsAttachmentRef(f("id"), f("content_type"), a["size"]!!.jsonPrimitive.long, f("sha256"), a["name"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content.orEmpty())
            }.orEmpty()
            check(kind == "mms" || attachments.isEmpty())
            SignedJob(s("job_id"), s("to"), s("text"), sim, o["lease_expires"]!!.jsonPrimitive.long, s("challenge"), kind = kind, subject = subject, attachments = attachments)
        } catch (e: Exception) { bad("bad_manifest") }
    }

    // ---- MMS (docs/superpowers/specs/2026-12-25-mms-design.md 3.5) ----

    override suspend fun uploadMms(items: List<com.a42r.smsgateway.mms.MmsUploadItem>): com.a42r.smsgateway.mms.MmsMetaOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "POST", MESSAGES_PATH, mmsMessagesJson(items)) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.mms.MmsMetaOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.isSuccessful -> parseMmsAck(it)
                it.code == 409 && errorCode(it) == "duplicate" -> com.a42r.smsgateway.mms.MmsMetaOutcome.Duplicate
                it.code == 413 -> com.a42r.smsgateway.mms.MmsMetaOutcome.TooLarge
                it.code == 422 -> errorObject(it).let { o -> com.a42r.smsgateway.mms.MmsMetaOutcome.Invalid(o?.second?.let(::messageIndex), o?.first) }
                it.code == 429 -> com.a42r.smsgateway.mms.MmsMetaOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
                it.code >= 500 -> com.a42r.smsgateway.mms.MmsMetaOutcome.RetryLater(it.code)
                else -> com.a42r.smsgateway.mms.MmsMetaOutcome.Rejected(it.code)
            }
        }
    }

    /** `acked` plus the optional `parts_needed` object; an unreadable body acknowledges nothing (the caller retries). */
    private fun parseMmsAck(resp: okhttp3.Response): com.a42r.smsgateway.mms.MmsMetaOutcome = try {
        val text = resp.peekBody(MAX_ACK_BODY + 1).string()
        if (text.length > MAX_ACK_BODY) com.a42r.smsgateway.mms.MmsMetaOutcome.Ok(emptyList(), emptyMap())
        else {
            val o = Json.parseToJsonElement(text) as JsonObject
            val acked = (o["acked"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }.orEmpty()
            val needed = (o["parts_needed"] as? JsonObject)?.mapValues { (_, v) ->
                (v as? kotlinx.serialization.json.JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> !p.isString }?.intOrNull }.orEmpty()
            }.orEmpty()
            com.a42r.smsgateway.mms.MmsMetaOutcome.Ok(acked, needed)
        }
    } catch (e: Exception) { com.a42r.smsgateway.mms.MmsMetaOutcome.Ok(emptyList(), emptyMap()) }

    override suspend fun putPart(deviceMsgId: String, ordinal: Int, body: com.a42r.smsgateway.mms.PartBody): com.a42r.smsgateway.mms.PartOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        if (!MSG_ID.matches(deviceMsgId) || ordinal < 0) return@withContext com.a42r.smsgateway.mms.PartOutcome.Rejected(400)
        val path = "/api/v1/device/messages/$deviceMsgId/parts/$ordinal"
        val base = pairing.serverUrl.trimEnd('/')
        if (!base.startsWith("https://") && !allowInsecure) throw InsecureServerException()
        val headers = try { DeviceAuthHeaders.buildWithDigest(pairing.deviceAuth, signer, "PUT", path, body.sha256Hex, now()) }
        catch (e: Exception) { throw GatewayIoException("sign_failed", e) }
        val req = Request.Builder().url(base + path).put(object : okhttp3.RequestBody() {
            override fun contentType() = "application/octet-stream".toMediaType()
            override fun contentLength() = body.size
            override fun writeTo(sink: okio.BufferedSink) {
                var sent = 0L
                body.open().use { ins -> val buf = ByteArray(16 * 1024); while (true) { val n = ins.read(buf); if (n < 0) break; sink.write(buf, 0, n); sent += n } }
                if (sent != body.size) throw IOException("part_changed")      // the provider changed under us: abandon, never send a short body
            }
        }).apply { headers.forEach { (k, v) -> header(k, v) } }.build()
        val resp = try { client.newCall(req).execute() } catch (e: IOException) { return@withContext com.a42r.smsgateway.mms.PartOutcome.RetryLater(null) }
        resp.use { partOutcome(it, pairing.deviceId) }
    }

    override suspend fun putPartMissing(deviceMsgId: String, ordinal: Int): com.a42r.smsgateway.mms.PartOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        if (!MSG_ID.matches(deviceMsgId) || ordinal < 0) return@withContext com.a42r.smsgateway.mms.PartOutcome.Rejected(400)
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "PUT", "/api/v1/device/messages/$deviceMsgId/parts/$ordinal/missing", ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.mms.PartOutcome.RetryLater(null) }
        resp.use { partOutcome(it, pairing.deviceId) }
    }

    private suspend fun partOutcome(it: okhttp3.Response, deviceId: String): com.a42r.smsgateway.mms.PartOutcome = when {
        it.code == 401 -> unauthorized(it, deviceId)
        it.isSuccessful -> { if (state.pairingInvalid) state.pairingInvalid = false; com.a42r.smsgateway.mms.PartOutcome.Stored }
        it.code == 410 -> com.a42r.smsgateway.mms.PartOutcome.Deleted
        it.code == 404 -> com.a42r.smsgateway.mms.PartOutcome.Unknown
        it.code == 507 -> com.a42r.smsgateway.mms.PartOutcome.QuotaExceeded
        it.code == 413 || it.code == 422 -> com.a42r.smsgateway.mms.PartOutcome.Refused(it.code, errorCode(it))
        it.code == 429 -> com.a42r.smsgateway.mms.PartOutcome.RateLimited(it.header("Retry-After")?.trim()?.toLongOrNull())
        it.code >= 500 -> com.a42r.smsgateway.mms.PartOutcome.RetryLater(it.code)
        else -> com.a42r.smsgateway.mms.PartOutcome.Rejected(it.code)
    }

    override suspend fun downloadAttachment(jobId: String, attachmentId: String, dest: java.io.File, maxBytes: Long): com.a42r.smsgateway.mms.DownloadOutcome = withContext(Dispatchers.IO) {
        val pairing = store.load() ?: throw NotPairedException()
        if (!JOB_ID.matches(jobId) || !JOB_ID.matches(attachmentId)) return@withContext com.a42r.smsgateway.mms.DownloadOutcome.Refused(400)
        val resp = try { call(pairing.serverUrl, pairing.deviceAuth, "GET", "/api/v1/device/jobs/$jobId/attachments/$attachmentId", ByteArray(0)) }
        catch (e: GatewayIoException) { return@withContext com.a42r.smsgateway.mms.DownloadOutcome.RetryLater(null) }
        resp.use {
            when {
                it.code == 401 -> unauthorized(it, pairing.deviceId)
                it.code == 403 || it.code == 404 || it.code == 410 -> com.a42r.smsgateway.mms.DownloadOutcome.Gone(it.code)
                it.code >= 500 -> com.a42r.smsgateway.mms.DownloadOutcome.RetryLater(it.code)
                !it.isSuccessful -> com.a42r.smsgateway.mms.DownloadOutcome.Refused(it.code)
                (it.body?.contentLength() ?: -1) > maxBytes -> com.a42r.smsgateway.mms.DownloadOutcome.Refused(it.code)
                else -> try {
                    val md = java.security.MessageDigest.getInstance("SHA-256"); var total = 0L
                    dest.outputStream().use { out ->
                        val src = it.body!!.byteStream(); val buf = ByteArray(16 * 1024)
                        while (true) {
                            val n = src.read(buf); if (n < 0) break
                            total += n; if (total > maxBytes) return@withContext com.a42r.smsgateway.mms.DownloadOutcome.Refused(it.code)
                            md.update(buf, 0, n); out.write(buf, 0, n)
                        }
                    }
                    com.a42r.smsgateway.mms.DownloadOutcome.Ok(total, md.digest().joinToString("") { b -> "%02x".format(b) })
                } catch (e: IOException) { com.a42r.smsgateway.mms.DownloadOutcome.RetryLater(null) }
            }
        }
    }

    private fun simJson(s: com.a42r.smsgateway.pairing.SimInfo) = JsonObject(buildMap {
        put("subscription_id", JsonPrimitive(s.subscriptionId)); put("number", JsonPrimitive(s.number))
        put("label", s.label?.let { l -> JsonPrimitive(l) } ?: JsonNull)
        s.mmsMaxBytes?.let { n -> put("mms_max_bytes", JsonPrimitive(n)) }
    })

    companion object {
        const val PULL_PATH = "/api/v1/device/jobs/pull"
        const val HEARTBEAT_PATH = "/api/v1/device/heartbeat"
        const val TOKEN_PATH = "/api/v1/device/fcm-token"
        const val CONTACTS_PATH = "/api/v1/device/contacts"
        const val CONTACT_CHANGES_PATH = "/api/v1/device/contacts/changes"
        const val CONTACT_RESULTS_PATH = "/api/v1/device/contacts/changes/result"
        const val MAX_CHANGES_BODY = 2_000_000L
        const val MESSAGES_PATH = "/api/v1/device/messages"
        const val SYNC_CURSOR_PATH = "/api/v1/device/sync-cursor"
        const val ACCOUNT_PATH = "/api/v1/device/account"
        const val AUTH_PATH = "/api/v1/device/auth"
        const val AUTH_PENDING_PATH = "/api/v1/device/auth/pending"
        private const val MAX_AUTH_BODY = 32 * 1024L
        private const val MAX_AUTH_VIEWS = 10
        /** 100 acked ids of up to 128 chars each. */
        private const val MAX_ACK_BODY = 64 * 1024L
        private val MESSAGE_INDEX = Regex("^messages\\[(\\d{1,3})]$")
        internal fun messageIndex(detail: String): Int? = MESSAGE_INDEX.find(detail.trim())?.groupValues?.get(1)?.toIntOrNull()

        /** Compact JSON in the documented shape; deterministic, so a resend of the same batch is byte-identical. */
        fun messagesJson(items: List<UploadItem>): ByteArray = JsonObject(mapOf("messages" to kotlinx.serialization.json.JsonArray(items.map { m ->
            JsonObject(linkedMapOf(
                "device_msg_id" to JsonPrimitive(m.deviceMsgId), "direction" to JsonPrimitive(m.direction),
                "address" to JsonPrimitive(m.address), "body" to JsonPrimitive(m.body),
                "sim_subscription_id" to (m.simSubscriptionId?.let { JsonPrimitive(it) } ?: JsonNull), "ts_ms" to JsonPrimitive(m.tsMs),
            ))
        }))).toString().toByteArray(Charsets.UTF_8)
        private val MSG_ID = Regex("[A-Za-z0-9_-]{1,128}")

        /** Compact JSON of an MMS batch: the SMS fields plus `kind`, `subject`, `participants`, `mms_message_id` and `parts`. */
        fun mmsMessagesJson(items: List<com.a42r.smsgateway.mms.MmsUploadItem>): ByteArray = JsonObject(mapOf("messages" to kotlinx.serialization.json.JsonArray(items.map { m ->
            JsonObject(buildMap {
                put("device_msg_id", JsonPrimitive(m.deviceMsgId)); put("direction", JsonPrimitive(m.direction))
                put("address", JsonPrimitive(m.address)); put("body", JsonPrimitive(m.body))
                put("sim_subscription_id", m.simSubscriptionId?.let { JsonPrimitive(it) } ?: JsonNull); put("ts_ms", JsonPrimitive(m.tsMs))
                put("kind", JsonPrimitive("mms"))
                m.subject?.let { put("subject", JsonPrimitive(it)) }
                if (m.participants.isNotEmpty()) put("participants", kotlinx.serialization.json.JsonArray(m.participants.map { p -> JsonPrimitive(p) }))
                m.mmsMessageId?.let { put("mms_message_id", JsonPrimitive(it)) }
                put("parts", kotlinx.serialization.json.JsonArray(m.parts.map { p ->
                    JsonObject(buildMap {
                        put("ordinal", JsonPrimitive(p.ordinal)); put("content_type", JsonPrimitive(p.contentType)); put("size", JsonPrimitive(p.size))
                        p.name?.let { n -> put("name", JsonPrimitive(n)) }
                        put("role", JsonPrimitive(p.role)); p.thumbOf?.let { t -> put("thumb_of", JsonPrimitive(t)) }
                    })
                }))
            })
        }))).toString().toByteArray(Charsets.UTF_8)
        private const val MAX_BODY = 64 * 1024L
        private const val MAX_ERROR_BODY = 4 * 1024L
        private const val TAG = "GwApi"
        private val JOB_ID = Regex("[A-Za-z0-9_-]{1,64}")
        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .followRedirects(false).followSslRedirects(false)
            .connectTimeout(15, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).writeTimeout(20, TimeUnit.SECONDS).build()
    }
}
