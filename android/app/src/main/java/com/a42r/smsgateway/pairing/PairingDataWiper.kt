package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.GatewayState
import com.a42r.smsgateway.data.JobLedger
import kotlinx.coroutines.CancellationException

/**
 * Everything that belongs to a pairing besides its secrets: pending job reports, contacts sync state, the inbound outbox (message
 * content), its ledger and history progress, and the plain paired-device id. The ONE list every wipe path forgets (Unpair, re-pair,
 * a failed pairing, the server removing the phone, and a definitive reset of the encrypted pairing store). Each step is best effort:
 * one failing step never stops the others.
 */
class PairingDataWiper(
    private val ledger: JobLedger?,
    private val forgetContacts: () -> Unit,
    private val forgetInbound: suspend () -> Unit,
    private val state: GatewayState?,
) {
    suspend fun forget() {
        runCatching { state?.pairedDeviceId = null }
        runCatching { ledger?.clear() }
        runCatching { forgetContacts() }
        try { forgetInbound() } catch (e: CancellationException) { throw e } catch (e: Exception) { /* rows of another pairing are never uploaded anyway */ }
    }
}
