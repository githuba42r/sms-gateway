package com.a42r.smsgateway.mms

import java.security.MessageDigest

/**
 * The idempotency key (`device_msg_id`) of an MMS read from the telephony provider. SHA-256 hex (64 chars). The `mms-` prefix keeps
 * it from ever colliding with the SMS key space ([com.a42r.smsgateway.sms.InboundKey]). With the MMS Message-ID it is stable across
 * provider re-numbering, backup/restore and re-reads; without it the provider row id and date (the provider's own unit, seconds)
 * are used. Pinned by `docs/test-vectors-mms.json` (`device_msg_id`).
 */
object MmsKey {
    fun of(direction: String, mId: String?, providerId: Long, dateS: Long): String {
        val text = if (!mId.isNullOrEmpty()) "mms-v1|$direction|$mId" else "mms-v1p|$direction|$providerId|$dateS"
        return MessageDigest.getInstance("SHA-256").digest(text.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }
}
