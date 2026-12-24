package com.a42r.smsgateway.data

/**
 * The paired device id for the SMS intake, which must keep a message even while secure storage is momentarily unreadable (the
 * Keystore is often busy right after unlock, exactly when telephony redelivers the SMS that arrived while the phone was locked).
 * The id is not a secret (the server shows it in the web UI), so a plain copy lives in `gw_state`: written after every pairing,
 * removed first on every wipe. A READABLE store always wins: "readable and unpaired" is unpaired whatever the copy says.
 */
object PairedDeviceId {
    fun resolve(store: PairingStore, state: GatewayState): String? {
        runCatching { store.load() }.getOrNull()?.let { return it.deviceId }
        if (runCatching { store.available }.getOrDefault(false)) return null
        return runCatching { state.pairedDeviceId }.getOrNull()
    }

    /** App start: installs paired before the copy existed get it; a stale copy goes. Nothing changes while the store is unreadable. */
    fun mirror(store: PairingStore, state: GatewayState) {
        if (!runCatching { store.available }.getOrDefault(false)) return
        val id = runCatching { store.load() }.getOrNull()?.deviceId
        if (state.pairedDeviceId != id) state.pairedDeviceId = id
    }
}
