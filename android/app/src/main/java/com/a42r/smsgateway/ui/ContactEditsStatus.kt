package com.a42r.smsgateway.ui

import com.a42r.smsgateway.contacts.ContactsApplyStatus

/** What the Heartbeat and status page says about contact edits from the web (Task 59). Pure, so it is JVM-tested. */
sealed interface ContactEditsStatus {
    /** WRITE_CONTACTS not granted: "Off: permission not granted". */
    object Off : ContactEditsStatus
    /** WRITE_CONTACTS granted but READ_CONTACTS is not (finding a contact needs it). */
    object NeedsRead : ContactEditsStatus
    object Waiting : ContactEditsStatus
    data class Applied(val total: Int, val timeMs: Long) : ContactEditsStatus
    data class Failed(val error: String, val timeMs: Long) : ContactEditsStatus

    companion object {
        fun of(writeGranted: Boolean, readGranted: Boolean, s: ContactsApplyStatus?): ContactEditsStatus = when {
            !writeGranted -> Off
            !readGranted -> NeedsRead
            s == null -> Waiting
            s.error != null -> Failed(s.error, s.lastRunMs)
            s.lastAppliedMs == null || s.totalApplied == 0 -> Waiting
            else -> Applied(s.totalApplied, s.lastAppliedMs)
        }
    }
}
