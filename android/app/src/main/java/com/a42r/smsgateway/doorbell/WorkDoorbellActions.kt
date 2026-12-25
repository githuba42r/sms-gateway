package com.a42r.smsgateway.doorbell

/** Doorbell dispatch targets as plain functions (JVM-testable); AppModule binds them to WorkScheduler. */
class WorkDoorbellActions(
    private val send: () -> Unit,
    private val sync: () -> Unit,
    private val heartbeatNow: () -> Unit,
    private val unpairNow: (String) -> Unit = {},
    private val contactsNow: () -> Unit = {},
    private val contactsApplyNow: () -> Unit = {},
) : DoorbellActions {
    override fun enqueueSend() = send()
    override fun requestSync() = sync()
    override fun requestPing() = heartbeatNow()
    override fun requestContacts() = contactsNow()
    override fun requestContactsApply() = contactsApplyNow()
    override fun unpair(deviceId: String) = unpairNow(deviceId)
}
