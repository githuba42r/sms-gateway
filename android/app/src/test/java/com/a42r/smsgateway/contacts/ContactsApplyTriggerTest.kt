package com.a42r.smsgateway.contacts

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.work.WorkNames
import com.a42r.smsgateway.work.ReportPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.WorkInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Task 59: when the apply worker is queued, and the worker policy. */
class ContactsApplyTriggerTest {
    private var paired = true
    private var queued = 0
    private var t = 1_000_000L
    private val trigger = ContactsApplyTrigger(ContactsApplyStore(MemoryKv()), { paired }, { queued++ }, { t })

    @Test fun requestsAlwaysQueueWhilePaired() { trigger.request(); trigger.request(); assertEquals(2, queued); paired = false; trigger.request(); assertEquals(2, queued) }

    @Test fun appStartChecksOncePerTenMinutes() {
        trigger.onAppStart(); trigger.onAppStart(); assertEquals(1, queued)
        t += ContactsApplyTrigger.START_GAP_MS - 1; trigger.onAppStart(); assertEquals(1, queued)
        t += 1; trigger.onAppStart(); assertEquals(2, queued)
        paired = false; t += 10 * ContactsApplyTrigger.START_GAP_MS; trigger.onAppStart(); assertEquals(2, queued)
    }

    @Test fun uniqueWorkNamesAreCancelledOnUnpair() {
        assertEquals("contacts-apply", WorkNames.CONTACTS_APPLY)
        assertTrue(WorkNames.CONTACTS_APPLY in WorkNames.all && WorkNames.CONTACTS_APPLY_RETRY in WorkNames.all)
        assertEquals(WorkNames.all.size, WorkNames.all.toSet().size)
    }

    @Test fun aRequestDuringARunAppendsExactlyOneFollowUp() {
        // WorkScheduler.enqueueContactsApply uses ReportPolicy: idle replaces, running appends one, queued behind a run keeps.
        assertEquals(ExistingWorkPolicy.REPLACE, ReportPolicy.choose(emptyList(), false))
        assertEquals(ExistingWorkPolicy.APPEND_OR_REPLACE, ReportPolicy.choose(listOf(WorkInfo.State.RUNNING), false))
        assertEquals(ExistingWorkPolicy.KEEP, ReportPolicy.choose(listOf(WorkInfo.State.RUNNING, WorkInfo.State.ENQUEUED), false))
        assertEquals(ExistingWorkPolicy.APPEND_OR_REPLACE, ReportPolicy.choose(emptyList(), true))
    }

    @Test fun workerSpecIsNetworkConstrainedExpeditedWithBackoff() {
        val src = java.io.File("src/main/java/com/a42r/smsgateway/work/WorkScheduler.kt").takeIf { it.exists() } ?: java.io.File("app/src/main/java/com/a42r/smsgateway/work/WorkScheduler.kt")
        val body = src.readText().substringAfter("fun enqueueContactsApply(").substringBefore("fun enqueueContactsApplyRetry")
        for (s in listOf("setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)", "setConstraints(connected)", "setBackoffCriteria(BackoffPolicy.EXPONENTIAL", "ContactsApplyWorker")) assertTrue(s, body.contains(s))
    }
}
