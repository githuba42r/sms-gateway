package com.a42r.smsgateway.ui

/** What the system says about one runtime permission. [canAskAgain] is `shouldShowRequestPermissionRationale`. */
data class PermissionSnapshot(val granted: Boolean, val asked: Boolean, val canAskAgain: Boolean)

data class ChecklistInputs(
    val sdk: Int,
    val sendSms: PermissionSnapshot,
    val phone: PermissionSnapshot,
    val notifications: PermissionSnapshot,
    /** Battery optimisation exemption AND not background-restricted. */
    val batteryUnrestricted: Boolean,
    /** READ_CONTACTS. Optional: it never blocks "all set" and is never nagged about. */
    val contacts: PermissionSnapshot = PermissionSnapshot(granted = false, asked = false, canAskAgain = true),
    /** WRITE_CONTACTS (Task 59): optional, only for applying contact edits made in the web app. Never blocks "all set". */
    val writeContacts: PermissionSnapshot = PermissionSnapshot(granted = false, asked = false, canAskAgain = true),
    /** RECEIVE_SMS (Task 17): required for inbound; without it the receiver does nothing. Defaults to not granted. */
    val receiveSms: PermissionSnapshot = PermissionSnapshot(granted = false, asked = false, canAskAgain = true),
    /** READ_SMS (Task 17): optional, only for uploading existing messages / the web Resync. Never blocks "all set". */
    val readSms: PermissionSnapshot = PermissionSnapshot(granted = false, asked = false, canAskAgain = true),
    /** RECEIVE_MMS: optional, only the early "an MMS is arriving" wake-up (MMS are read from the provider with READ_SMS). Never blocks "all set". */
    val receiveMms: PermissionSnapshot = PermissionSnapshot(granted = false, asked = false, canAskAgain = true),
)

data class ChecklistRow(val id: Id, val state: State) {
    /** [ReceiveSms] (required) and [ReadSms] (optional) are the Task 17 rows. */
    enum class Id { SendSms, PhoneInfo, Notifications, Battery, ReceiveSms, Contacts, RestrictedSettings, ReadSms, WriteContacts, ReceiveMms }
    /** [Optional] = contacts permission never asked; [NotAllowed] = denied/revoked but can be asked again. Neither counts against "all set". */
    enum class State { Ok, NeedsAction, PermanentlyDenied, NotApplicable, Guidance, Optional, NotAllowed }
}

data class Checklist(val rows: List<ChecklistRow>, val allSet: Boolean, val highlightRestricted: Boolean) {
    companion object {
        /** Offered, never demanded: they do not count against "all set" and are not asked again after a denial. */
        val OPTIONAL = setOf(ChecklistRow.Id.Contacts, ChecklistRow.Id.ReadSms, ChecklistRow.Id.WriteContacts, ChecklistRow.Id.ReceiveMms)

        /** Pure: every row state is derived from [i]. [extraRows] (later tasks) are placed before the restricted-settings guidance. */
        fun build(i: ChecklistInputs, extraRows: List<ChecklistRow> = emptyList()): Checklist {
            fun perm(id: ChecklistRow.Id, s: PermissionSnapshot) = ChecklistRow(id, when (PermissionAdvice.of(s.granted, s.asked, s.canAskAgain, i.sdk).state) {
                PermissionAdvice.State.Granted -> ChecklistRow.State.Ok
                PermissionAdvice.State.PermanentlyDenied -> ChecklistRow.State.PermanentlyDenied
                PermissionAdvice.State.CanAsk -> ChecklistRow.State.NeedsAction
            })
            fun optional(id: ChecklistRow.Id, s: PermissionSnapshot) = ChecklistRow(id, when (PermissionAdvice.of(s.granted, s.asked, s.canAskAgain, i.sdk).state) {
                PermissionAdvice.State.Granted -> ChecklistRow.State.Ok
                PermissionAdvice.State.PermanentlyDenied -> ChecklistRow.State.PermanentlyDenied
                PermissionAdvice.State.CanAsk -> if (s.asked) ChecklistRow.State.NotAllowed else ChecklistRow.State.Optional
            })
            val permRows = listOf(
                perm(ChecklistRow.Id.SendSms, i.sendSms),
                perm(ChecklistRow.Id.ReceiveSms, i.receiveSms),
                perm(ChecklistRow.Id.PhoneInfo, i.phone),
                if (i.sdk >= 33) perm(ChecklistRow.Id.Notifications, i.notifications) else ChecklistRow(ChecklistRow.Id.Notifications, ChecklistRow.State.NotApplicable),
            )
            val battery = ChecklistRow(ChecklistRow.Id.Battery, if (i.batteryUnrestricted) ChecklistRow.State.Ok else ChecklistRow.State.NeedsAction)
            val guidance = if (i.sdk >= 33) listOf(ChecklistRow(ChecklistRow.Id.RestrictedSettings, ChecklistRow.State.Guidance)) else emptyList()
            val contacts = optional(ChecklistRow.Id.Contacts, i.contacts)
            val readSms = optional(ChecklistRow.Id.ReadSms, i.readSms)
            val writeContacts = optional(ChecklistRow.Id.WriteContacts, i.writeContacts)
            val receiveMms = optional(ChecklistRow.Id.ReceiveMms, i.receiveMms)
            val rows = permRows + battery + contacts + writeContacts + readSms + receiveMms + extraRows + guidance
            val allSet = rows.filter { it.state != ChecklistRow.State.Guidance && it.id !in OPTIONAL }.all { it.state == ChecklistRow.State.Ok || it.state == ChecklistRow.State.NotApplicable }
            // A blocked SMS permission (send, receive or read) is what Android's restricted settings cause for sideloaded apps.
            return Checklist(rows, allSet, i.sdk >= 33 && (permRows + readSms + receiveMms).any { it.state == ChecklistRow.State.PermanentlyDenied })
        }
    }
}
