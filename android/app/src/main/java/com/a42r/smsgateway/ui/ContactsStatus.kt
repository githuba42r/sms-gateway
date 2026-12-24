package com.a42r.smsgateway.ui

import com.a42r.smsgateway.contacts.ContactsSyncResult

/** What the Heartbeat and status page says about contacts sync. Pure, so it is JVM-tested. */
sealed interface ContactsStatus {
    /** Permission never granted (never asked or dismissed): "Off: permission not granted". */
    object Off : ContactsStatus
    /** Denied or revoked after having been asked: "Not allowed". */
    object NotAllowed : ContactsStatus
    /** Permission granted, nothing uploaded yet. */
    object Waiting : ContactsStatus
    data class Synced(val count: Int, val timeMs: Long, val truncated: Boolean) : ContactsStatus
    data class Failed(val error: String, val timeMs: Long) : ContactsStatus

    companion object {
        fun of(granted: Boolean, asked: Boolean, last: ContactsSyncResult?, lastOk: ContactsSyncResult?): ContactsStatus = when {
            !granted -> if (asked) NotAllowed else Off
            last == null -> Waiting
            !last.ok -> Failed(last.error ?: "error", last.timeMs)
            else -> Synced(last.count, last.timeMs, last.truncated)
        }
    }
}
