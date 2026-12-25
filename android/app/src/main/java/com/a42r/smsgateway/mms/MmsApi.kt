package com.a42r.smsgateway.mms

import java.io.File
import java.io.InputStream

/** One manifest attachment of an MMS job (docs/superpowers/specs/2026-12-25-mms-design.md 3.5). Names are message content: never log them. */
data class MmsAttachmentRef(val id: String, val contentType: String, val size: Long, val sha256: String, val name: String)

/** One part of an inbound MMS as declared to the server. [role] is `content` or `thumb` (then [thumbOf] is the content part's ordinal). */
data class MmsPartDecl(val ordinal: Int, val contentType: String, val size: Long, val name: String?, val role: String, val thumbOf: Int?)

/** One MMS of a `POST /api/v1/device/messages` batch (`kind":"mms"`). Message content: never log it. */
data class MmsUploadItem(
    val deviceMsgId: String, val direction: String, val address: String, val body: String, val simSubscriptionId: Int?, val tsMs: Long,
    val subject: String?, val participants: List<String>, val mmsMessageId: String?, val parts: List<MmsPartDecl>,
)

/** The server's answer to a batch of MMS items. */
sealed interface MmsMetaOutcome {
    /** [acked]: stored (or already stored). [partsNeeded]: device_msg_id to the ordinals the server still wants (absent = none). */
    data class Ok(val acked: List<String>, val partsNeeded: Map<String, List<Int>>) : MmsMetaOutcome
    /** 409 `duplicate`: the batch is already stored, with nothing more wanted. */
    object Duplicate : MmsMetaOutcome
    /** 422: [index] is the offending item (`messages[i]`), null = the batch as a whole. */
    data class Invalid(val index: Int?, val code: String?) : MmsMetaOutcome
    object TooLarge : MmsMetaOutcome
    data class RateLimited(val retryAfterS: Long?) : MmsMetaOutcome
    data class Rejected(val http: Int) : MmsMetaOutcome
    data class RetryLater(val http: Int?) : MmsMetaOutcome
}

/** What a single part PUT (or `/missing`) came to. */
sealed interface PartOutcome {
    /** 200 `stored` or `duplicate`. */
    object Stored : PartOutcome
    /** 410 `deleted`: the message was deleted on the server (tombstone); drop it, parts included. */
    object Deleted : PartOutcome
    /** 404: the server does not know the message/ordinal (re-send the metadata). */
    object Unknown : PartOutcome
    /** 413 / 422 `size_mismatch` / other 422: this part can never be stored as it is. */
    data class Refused(val http: Int, val code: String?) : PartOutcome
    /** 507: the account's attachment quota is full. */
    object QuotaExceeded : PartOutcome
    data class RateLimited(val retryAfterS: Long?) : PartOutcome
    data class Rejected(val http: Int) : PartOutcome
    data class RetryLater(val http: Int?) : PartOutcome
}

/** A part body that can be read twice: once to hash it, once to send it (nothing is copied; the provider is the source). */
interface PartBody {
    /** Exact length in bytes. */
    val size: Long
    /** Lowercase hex SHA-256 of the bytes. */
    val sha256Hex: String
    /** A fresh stream over the same bytes; it must deliver exactly [size] bytes or the send is abandoned. */
    fun open(): InputStream
}

sealed interface DownloadOutcome {
    /** Written to the file; [size] and [sha256Hex] are what was actually received. */
    data class Ok(val size: Long, val sha256Hex: String) : DownloadOutcome
    /** 403 not_leasing_device / 410 lease_expired / 404: the phone must not send this job. */
    data class Gone(val http: Int) : DownloadOutcome
    /** Bigger than the cap or any other refusal. */
    data class Refused(val http: Int?) : DownloadOutcome
    /** 5xx / network. */
    data class RetryLater(val http: Int?) : DownloadOutcome
}

/**
 * The MMS half of the device API (docs/superpowers/specs/2026-12-25-mms-design.md 3.5), a thin seam so the upload and send state machines are
 * tested against a fake. [com.a42r.smsgateway.net.OkHttpGatewayApi] implements it. Every call throws
 * [com.a42r.smsgateway.net.PairingInvalidException] on a 401, exactly like the SMS calls.
 */
interface MmsApi {
    /** `POST /api/v1/device/messages` with `kind:"mms"` items (at most [MAX_MMS_BATCH]). */
    suspend fun uploadMms(items: List<MmsUploadItem>): MmsMetaOutcome

    /** `PUT /api/v1/device/messages/{id}/parts/{ordinal}`; the body's SHA-256 is part of the signature. */
    suspend fun putPart(deviceMsgId: String, ordinal: Int, body: PartBody): PartOutcome

    /** `PUT .../parts/{ordinal}/missing`: the provider part is gone (the user deleted it on the phone). */
    suspend fun putPartMissing(deviceMsgId: String, ordinal: Int): PartOutcome

    /** `GET /api/v1/device/jobs/{job_id}/attachments/{attachment_id}` into [dest], at most [maxBytes]. */
    suspend fun downloadAttachment(jobId: String, attachmentId: String, dest: File, maxBytes: Long): DownloadOutcome

    companion object { const val MAX_MMS_BATCH = 20 }
}
