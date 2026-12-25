package com.a42r.smsgateway.heartbeat

import android.util.Log
import com.a42r.smsgateway.fcm.TokenSyncResult
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.GatewayIoException
import com.a42r.smsgateway.net.HeartbeatOutcome
import com.a42r.smsgateway.net.NotPairedException
import com.a42r.smsgateway.net.PairingInvalidException
import kotlinx.coroutines.CancellationException

sealed interface RunOutcome {
    /** Finished (success, or an error that retrying cannot fix): the next period or button press tries again. */
    object Done : RunOutcome
    /** Transient failure: WorkManager exponential backoff. */
    object Retry : RunOutcome
    /** The server asked us to wait: a delayed one-time follow-up, never WorkManager's own backoff. */
    data class RetryAfter(val seconds: Long) : RunOutcome
}

/**
 * One heartbeat run: (a) FCM token compare-and-PUT, (b) flush pending job reports, (c) the signed POST, (d) record the result for the UI.
 * The server's echoed `interval_s` is deliberately ignored: the phone owns its interval ([HeartbeatSettings]).
 */
class HeartbeatRunner(
    private val tokenSync: suspend () -> TokenSyncResult,
    private val flushReports: suspend () -> Unit,
    private val api: GatewayApi,
    private val collector: HeartbeatCollector,
    private val store: HeartbeatStore,
    private val now: () -> Long = { System.currentTimeMillis() },
    /** After an accepted heartbeat: refresh the cached owner account if unknown or a day old (best effort, never changes the outcome). */
    private val accountRefresh: suspend () -> Unit = {},
    /** The heartbeat answer said web contact edits wait for this phone (Task 59): fetch them even if the doorbell was missed. */
    private val onContactsChangesPending: () -> Unit = {},
) {
    /** [synced]: the token sync already ran just before (Ping and verify): its answer is reused, not repeated. */
    suspend fun run(attempt: Int, synced: TokenSyncResult? = null): RunOutcome {
        val token = synced ?: try { tokenSync() } catch (e: CancellationException) { throw e } catch (e: Exception) { TokenSyncResult.RetryLater }
        when (token) {
            TokenSyncResult.NotPaired, TokenSyncResult.Removed -> return RunOutcome.Done
            TokenSyncResult.PairingInvalid -> { record(HeartbeatResult.Kind.Unauthorized, 401); return RunOutcome.Done }
            else -> {}      // a token problem must not stop the heartbeat: it is what makes the phone show as online
        }
        try { flushReports() } catch (e: CancellationException) { throw e } catch (e: Exception) { Log.w(TAG, "report flush failed: ${e.javaClass.simpleName}") }

        val payload = collector.collect()
        val out = try { api.heartbeat(payload) }
        catch (e: CancellationException) { throw e }
        catch (e: com.a42r.smsgateway.net.DeviceRemovedException) { return RunOutcome.Done }       // wiped: nothing to record
        catch (e: PairingInvalidException) { record(HeartbeatResult.Kind.Unauthorized, 401); return RunOutcome.Done }
        catch (e: NotPairedException) { return RunOutcome.Done }
        catch (e: GatewayIoException) { HeartbeatOutcome.RetryLater(null) }
        catch (e: Exception) { Log.w(TAG, "heartbeat failed: ${e.javaClass.simpleName}"); HeartbeatOutcome.RetryLater(null) }

        return when (out) {
            is HeartbeatOutcome.Ok -> {
                store.saveSent(payload); out.serverTime?.let { store.saveClockSkew(it * 1000 - now()) }; record(HeartbeatResult.Kind.Ok, 200)
                Log.i(TAG, "heartbeat ok (server echoed interval ${out.serverIntervalS}, ignored)")
                if (out.contactsChangesPending) try { onContactsChangesPending() } catch (e: CancellationException) { throw e } catch (e: Exception) { Log.w(TAG, "contacts apply not queued: ${e.javaClass.simpleName}") }
                try { accountRefresh() } catch (e: CancellationException) { throw e } catch (e: Exception) { /* the row keeps what it had */ }
                RunOutcome.Done
            }
            is HeartbeatOutcome.RateLimited -> {
                record(HeartbeatResult.Kind.RateLimited, 429)
                RunOutcome.RetryAfter((out.retryAfterS ?: DEFAULT_RETRY_AFTER_S).coerceIn(MIN_RETRY_AFTER_S, MAX_RETRY_AFTER_S))
            }
            is HeartbeatOutcome.Rejected -> { record(HeartbeatResult.Kind.Rejected, out.http); RunOutcome.Done }
            is HeartbeatOutcome.RetryLater -> {
                record(if (out.http == null) HeartbeatResult.Kind.Network else HeartbeatResult.Kind.ServerError, out.http)
                if (attempt + 1 < MAX_ATTEMPTS) RunOutcome.Retry else RunOutcome.Done
            }
        }
    }

    private fun record(kind: HeartbeatResult.Kind, http: Int?) {
        store.record(HeartbeatResult(now(), kind, http)); Log.i(TAG, "heartbeat result=$kind http=$http")
    }

    companion object {
        const val MAX_ATTEMPTS = 6
        const val MIN_RETRY_AFTER_S = 30L
        const val MAX_RETRY_AFTER_S = 3_600L
        const val DEFAULT_RETRY_AFTER_S = 60L
        private const val TAG = "GwHeartbeat"
    }
}
