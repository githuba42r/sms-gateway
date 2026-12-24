package com.a42r.smsgateway.pairing

import android.util.Log
import com.a42r.smsgateway.data.Pairing
import com.a42r.smsgateway.data.PairingStore
import com.a42r.smsgateway.net.AccountOutcome
import com.a42r.smsgateway.net.DeviceRemovedException
import com.a42r.smsgateway.net.GatewayApi
import com.a42r.smsgateway.net.NotPairedException
import kotlinx.coroutines.CancellationException

enum class AccountSyncResult { Updated, Fresh, Failed, Removed, NotPaired }

/**
 * The account row on "Server & pairing": `GET /api/v1/device/account` (the shared signed client, so 401 device_unknown/
 * device_revoked wipes through the one handler) when the cached account is unknown or older than [MAX_AGE_MS]. Called after every
 * accepted heartbeat, which covers "once after pairing" (the heartbeat-now that follows it) and app start. The answer is cached in
 * the encrypted pairing blob in one write for the paired device only; a re-pair or any wipe forgets it with the pairing. A failure
 * keeps the cached account (or the masked `account.display` from register/heartbeat). Logs carry result codes only.
 */
class AccountSync(private val api: GatewayApi, private val store: PairingStore, private val now: () -> Long = { System.currentTimeMillis() }) {
    suspend fun refreshIfStale(): AccountSyncResult {
        val p = runCatching { store.load() }.getOrNull() ?: return AccountSyncResult.NotPaired
        val at = p.accountAtMs
        if (p.account != null && at != null && now() - at in 0 until MAX_AGE_MS) return AccountSyncResult.Fresh
        val out = try { api.account() }
            catch (e: CancellationException) { throw e }
            catch (e: DeviceRemovedException) { return AccountSyncResult.Removed }
            catch (e: NotPairedException) { return AccountSyncResult.NotPaired }
            catch (e: Exception) { Log.i(TAG, "account not refreshed: ${e.javaClass.simpleName}"); return AccountSyncResult.Failed }
        return when (out) {
            is AccountOutcome.Ok -> if (runCatching { store.updateAccount(p.deviceId, out.account, now()) }.getOrDefault(false)) {
                Log.i(TAG, "account refreshed"); AccountSyncResult.Updated
            } else { Log.i(TAG, "account not refreshed: store"); AccountSyncResult.Failed }
            is AccountOutcome.Failed -> { Log.i(TAG, "account not refreshed: ${out.code}"); AccountSyncResult.Failed }
        }
    }

    companion object {
        const val MAX_AGE_MS = 24 * 3_600_000L
        private const val TAG = "GwAccount"
    }
}

/** What the account row shows: "email (username)", the account id when there is no email, else the masked display; null = nothing known. */
object AccountLabel {
    fun of(p: Pairing): String? {
        p.account?.let { a ->
            return when {
                a.email != null && a.username != null -> "${a.email} (${a.username})"
                a.email != null -> a.email
                else -> a.accountId
            }
        }
        return p.accountDisplay
    }
}
