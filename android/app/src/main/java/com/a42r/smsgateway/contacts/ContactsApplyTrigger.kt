package com.a42r.smsgateway.contacts

/** Decides WHEN the apply worker is queued: the doorbell and the heartbeat answer always ask, an app start asks at most every 10 minutes. */
class ContactsApplyTrigger(
    private val store: ContactsApplyStore,
    private val isPaired: () -> Boolean,
    private val enqueue: () -> Unit,
    private val now: () -> Long = { System.currentTimeMillis() },
) {
    /** The `contacts_apply` doorbell, or `contacts_changes_pending` in a heartbeat answer. */
    fun request() { if (isPaired()) enqueue() }

    /** Every process start (a doorbell cold start included): one cheap check for edits whose doorbell was missed. */
    fun onAppStart() {
        if (!isPaired()) return
        val t = now(); val last = store.lastCheckMs
        if (last != null && t >= last && t - last < START_GAP_MS) return
        store.lastCheckMs = t
        enqueue()
    }

    companion object { const val START_GAP_MS = 10 * 60_000L }
}
