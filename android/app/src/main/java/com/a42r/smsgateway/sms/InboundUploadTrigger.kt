package com.a42r.smsgateway.sms

/**
 * The one way a new message (or a doorbell / app start) asks for an outbox upload: while the server's Retry-After from a 429 is
 * still running nothing is enqueued (the delayed `upload-inbound-retry` run is already queued and will take the new message too).
 */
class InboundUploadTrigger(
    private val status: InboundStatusStore,
    private val enqueue: () -> Unit,
    private val now: () -> Long = { System.currentTimeMillis() },
) {
    fun request() { if (!status.uploadDeferred(now())) enqueue() }
}
