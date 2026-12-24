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
)

data class ChecklistRow(val id: Id, val state: State) {
    /** [ReceiveSms] is reserved for Task 17, which appends its row via `Checklist.build(extraRows = ...)`. */
    enum class Id { SendSms, PhoneInfo, Notifications, Battery, ReceiveSms, Contacts, RestrictedSettings }
    /** [Optional] = contacts permission never asked; [NotAllowed] = denied/revoked but can be asked again. Neither counts against "all set". */
    enum class State { Ok, NeedsAction, PermanentlyDenied, NotApplicable, Guidance, Optional, NotAllowed }
}

data class Checklist(val rows: List<ChecklistRow>, val allSet: Boolean, val highlightRestricted: Boolean) {
    companion object {
        /** Pure: every row state is derived from [i]. [extraRows] (later tasks) are placed before the restricted-settings guidance. */
        fun build(i: ChecklistInputs, extraRows: List<ChecklistRow> = emptyList()): Checklist {
            fun perm(id: ChecklistRow.Id, s: PermissionSnapshot) = ChecklistRow(id, when (PermissionAdvice.of(s.granted, s.asked, s.canAskAgain, i.sdk).state) {
                PermissionAdvice.State.Granted -> ChecklistRow.State.Ok
                PermissionAdvice.State.PermanentlyDenied -> ChecklistRow.State.PermanentlyDenied
                PermissionAdvice.State.CanAsk -> ChecklistRow.State.NeedsAction
            })
            val permRows = listOf(
                perm(ChecklistRow.Id.SendSms, i.sendSms),
                perm(ChecklistRow.Id.PhoneInfo, i.phone),
                if (i.sdk >= 33) perm(ChecklistRow.Id.Notifications, i.notifications) else ChecklistRow(ChecklistRow.Id.Notifications, ChecklistRow.State.NotApplicable),
            )
            val battery = ChecklistRow(ChecklistRow.Id.Battery, if (i.batteryUnrestricted) ChecklistRow.State.Ok else ChecklistRow.State.NeedsAction)
            val guidance = if (i.sdk >= 33) listOf(ChecklistRow(ChecklistRow.Id.RestrictedSettings, ChecklistRow.State.Guidance)) else emptyList()
            val contacts = ChecklistRow(ChecklistRow.Id.Contacts, when (PermissionAdvice.of(i.contacts.granted, i.contacts.asked, i.contacts.canAskAgain, i.sdk).state) {
                PermissionAdvice.State.Granted -> ChecklistRow.State.Ok
                PermissionAdvice.State.PermanentlyDenied -> ChecklistRow.State.PermanentlyDenied
                PermissionAdvice.State.CanAsk -> if (i.contacts.asked) ChecklistRow.State.NotAllowed else ChecklistRow.State.Optional
            })
            val rows = permRows + battery + contacts + extraRows + guidance
            val allSet = rows.filter { it.state != ChecklistRow.State.Guidance && it.id != ChecklistRow.Id.Contacts }.all { it.state == ChecklistRow.State.Ok || it.state == ChecklistRow.State.NotApplicable }
            return Checklist(rows, allSet, i.sdk >= 33 && permRows.any { it.state == ChecklistRow.State.PermanentlyDenied })
        }
    }
}
