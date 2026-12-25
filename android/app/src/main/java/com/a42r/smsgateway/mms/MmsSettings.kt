package com.a42r.smsgateway.mms

import com.a42r.smsgateway.data.KeyValueStore

/**
 * The phone's own MMS switches (the server cannot change them). Lives in its own prefs file.
 *  - [sendEnabled]: "MMS sending (Beta)", OFF by default. Only while it is on does the phone advertise `mms_send`.
 *  - [historyWifiOnly]: attachments of OLDER messages (history upload / resync) are sent on an unmetered network only. Default on.
 * Unpairing switches [sendEnabled] off again: a new pairing opts in afresh.
 */
class MmsSettings(private val kv: KeyValueStore, private val onChange: () -> Unit = {}) {
    var sendEnabled: Boolean
        get() = kv.get(SEND) == "1"
        set(v) { val before = sendEnabled; kv.put(SEND, if (v) "1" else "0"); if (before != v) onChange() }

    var historyWifiOnly: Boolean
        get() = kv.get(WIFI_ONLY) != "0"
        set(v) { kv.put(WIFI_ONLY, if (v) "1" else "0") }

    fun reset() { sendEnabled = false }

    private companion object { const val SEND = "send_beta"; const val WIFI_ONLY = "history_wifi_only" }
}

/** What the phone tells the server it can do (`caps` of register and heartbeat). */
object MmsCaps {
    const val RECV = "mms_recv"
    const val SEND = "mms_send"

    /** Receive follows READ_SMS (the provider is the source); send needs SEND_SMS AND the Beta switch. */
    fun compute(readSms: Boolean, sendSms: Boolean, sendBeta: Boolean): List<String> =
        listOfNotNull(RECV.takeIf { readSms }, SEND.takeIf { sendSms && sendBeta })
}

/** The carrier limit the server needs for its size meter and the phone's own check when the carrier gives none. */
object MmsLimits {
    /** Server `MMS_SEND_FALLBACK_LIMIT`: used when the SIM's carrier limit is unknown. */
    const val FALLBACK_BYTES = 300 * 1024
    const val MAX_ATTACHMENTS = 10
    /** Bounds a plausible `maxMessageSize` (a bogus config must not disable the check or look like 0). */
    fun plausible(v: Int?): Int? = v?.takeIf { it in 30_000..50_000_000 }
}
