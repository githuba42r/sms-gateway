package com.a42r.smsgateway.auth

import android.util.Log
import com.a42r.smsgateway.net.GatewayApi
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.JsonPrimitive

/**
 * `GET /api/v1/device/auth/pending` when the app opens or resumes (§3.2): covers a missed notification, notifications denied, and a
 * push dropped while the account id was not cached yet. Each view gets the same strict checks as a push; requests this phone already
 * decided are skipped. Any failure (offline, 401 through the shared handler, an older server without the endpoint) changes nothing.
 */
class PendingAuthSync(
    private val api: GatewayApi, private val store: AuthRequestStore, private val inbox: AuthInbox,
    private val enabled: () -> Boolean, private val accountId: () -> String?,
    private val nowS: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    /** Number of requests now waiting, or null when the list could not be fetched. */
    suspend fun sync(): Int? {
        if (!enabled()) return null
        val out = try { api.authPending() } catch (e: CancellationException) { throw e } catch (e: Exception) {
            Log.i(TAG, "pending not fetched: ${e.javaClass.simpleName}"); return null
        }
        if (out !is AuthPendingOutcome.Ok) { Log.i(TAG, "pending not fetched: ${(out as AuthPendingOutcome.Failed).code}"); return null }
        val now = nowS(); val aid = accountId()
        val rings = out.views.filter { (it["status"] as? JsonPrimitive)?.content == "pending" }
            .mapNotNull { (AuthRingParser.fromView(it, now, aid) as? AuthParse.Ok)?.ring }
            .filterNot { store.isSpent(it.rid, it.st) }
        inbox.onPendingList(rings)
        Log.i(TAG, "pending: ${rings.size}")
        return rings.size
    }

    private companion object { const val TAG = "GwAuth" }
}
