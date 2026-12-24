package com.a42r.smsgateway.pairing

import com.a42r.smsgateway.data.Pairing

/** What the confirmation dialog shows. [host] is OkHttp's `HttpUrl.host` (+ port if not 443): IDNs appear as punycode. */
data class PendingPairing(val payload: PairingPayload, val code: String?, val host: String, val projectId: String)

/**
 * Confirm-before-pair. `prepare*` only parse and validate (and, for host + code, read the public bootstrap document);
 * nothing on the phone changes. [confirm] is the only call that wipes the old pairing and registers; [cancel] drops the
 * pending request and leaves everything as it was.
 */
class PairingSession(
    private val repo: PairingRepository,
    private val api: PairingApi,
    private val nowSeconds: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    @Volatile var pending: PendingPairing? = null
        private set

    fun prepareFromQr(json: String): PendingPairing {
        pending = null
        return prepare(PairingPayload.parse(json, nowSeconds()), null)
    }

    suspend fun prepareFromHostAndCode(hostInput: String, codeInput: String): PendingPairing {
        pending = null
        val url = ServerUrl.fromHostInput(hostInput)
        val code = codeInput.trim().uppercase()
        if (!CODE.matches(code)) throw PairingFailure(PairingError.InvalidPayload, "The code is 8 letters or digits")
        val body = api.bootstrap(ServerUrl.normalized(url))
        return prepare(PairingPayload.parseBootstrap(body, url), code)
    }

    private fun prepare(payload: PairingPayload, code: String?): PendingPairing {
        val fcm = repo.effectiveFcm(payload)
            ?: throw PairingFailure(PairingError.NoFcmOptions, "This server has not set up push (no FCM options in the pairing code)")
        return PendingPairing(payload, code, ServerUrl.hostLabel(payload.serverUrl), fcm.projectId).also { pending = it }
    }

    suspend fun confirm(): Result<Pairing> {
        val p = pending ?: throw IllegalStateException("nothing to confirm")
        pending = null
        return repo.pair(p.payload, p.code)
    }

    fun cancel() { pending = null }

    private companion object { val CODE = Regex("[A-Z0-9]{8}") }
}
