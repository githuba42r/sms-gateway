package com.a42r.smsgateway.doorbell

import android.content.Context
import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.work.WorkScheduler

class WorkDoorbellActions(private val context: Context, private val state: GatewayState) : DoorbellActions {
    override fun enqueueSend() = WorkScheduler.enqueueSend(context)
    // Tasks 17/18 replace these stubs; the counters show the doorbells arrived.
    override fun requestSync() = state.count("sync_doorbell_unhandled")
    override fun requestPing() = state.count("ping_doorbell_unhandled")
}
