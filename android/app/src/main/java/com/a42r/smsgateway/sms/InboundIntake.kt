package com.a42r.smsgateway.sms

import com.a42r.smsgateway.data.GatewayState

/**
 * What [SmsReceiver] does with one SMS_RECEIVED broadcast, synchronously on its goAsync thread: reassemble the parts, write the
 * messages DURABLY to the outbox, and only then schedule the upload. Not paired = nothing is stored (content must not wait for a
 * server that does not exist). Throws if the write failed; the message is then still in the phone's SMS inbox (the default SMS app
 * stores it), so a history upload can still bring it to the server.
 */
class InboundIntake(
    private val pairedDeviceId: () -> String?,
    private val outbox: InboundOutbox,
    private val scheduleUpload: () -> Unit,
    private val state: GatewayState? = null,
) {
    /** Number of new messages stored. [subId] -1 (or any negative) = unknown. */
    fun accept(parts: List<SmsPart>, subId: Int?, receivedAtMs: Long): Int {
        if (parts.isEmpty()) return 0
        val deviceId = runCatching { pairedDeviceId() }.getOrNull()
        if (deviceId == null) { state?.count("inbound_unpaired"); return 0 }
        val sub = subId?.takeIf { it >= 0 }
        val msgs = InboundAssembler.assemble(parts).map { m ->
            InboundSms("in", m.address?.trim()?.takeIf { it.isNotEmpty() } ?: UNKNOWN_SENDER, m.body, sub, timestamp(m.timestampMs, receivedAtMs))
        }
        val added = outbox.record(deviceId, msgs)
        if (added > 0) scheduleUpload()
        return added
    }

    companion object {
        const val UNKNOWN_SENDER = "unknown"
        private const val MAX_FUTURE_MS = 86_400_000L

        /** The SMS (service-centre) timestamp; the receive time if it is missing, zero or implausibly far in the future. */
        fun timestamp(smsTs: Long?, receivedAtMs: Long): Long =
            smsTs?.takeIf { it > 0 && it <= receivedAtMs + MAX_FUTURE_MS } ?: receivedAtMs
    }
}
