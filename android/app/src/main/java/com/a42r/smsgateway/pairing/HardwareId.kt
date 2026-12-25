package com.a42r.smsgateway.pairing

import android.annotation.SuppressLint
import android.content.Context
import android.provider.Settings
import com.a42r.smsgateway.data.KeyValueStore
import com.a42r.smsgateway.data.encryptedKv
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * The opaque per-install identifier the server uses to re-pair the same phone in place instead of adding a duplicate:
 * SHA-256 (64 lowercase hex) of `"smsgw-hw-v1:" + ANDROID_ID`. Never logged, never shown, not a secret.
 */
object HardwareId {
    /** The well-known broken ANDROID_ID shared by many old emulators and devices. */
    const val BROKEN_ANDROID_ID = "9774d56d682e549c"
    private const val PREFIX = "smsgw-hw-v1:"

    /** [installId] is only asked for when [androidId] is null, blank or the broken value. */
    fun compute(androidId: String?, installId: () -> String): String {
        val source = androidId?.trim()?.takeIf { it.isNotEmpty() && it != BROKEN_ANDROID_ID } ?: installId()
        return MessageDigest.getInstance("SHA-256").digest((PREFIX + source).toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }
}

fun interface HardwareIdSource { fun get(): String? }

/**
 * ANDROID_ID, or (when unusable) a random 32-byte install id kept in its own encrypted store. That store is excluded from backup
 * (allowBackup=false plus the extraction rules) and survives pairing wipes, but not an uninstall.
 */
class AndroidHardwareIdSource(private val context: Context) : HardwareIdSource {
    // Intended: ANDROID_ID is only ever sent salted and hashed (see HardwareId.compute); it is the stable re-register key, never shown or logged.
    @SuppressLint("HardwareIds")
    override fun get(): String? = try {
        HardwareId.compute(Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID)) { installId(encryptedKv(context, "gw_install")) }
    } catch (e: Exception) { null }          // no id: register without one (the server then inserts a new row)

    companion object {
        internal fun installId(kv: KeyValueStore): String {
            kv.get("install_id")?.takeIf { it.length == 64 }?.let { return it }
            val fresh = ByteArray(32).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
            if (!kv.put("install_id", fresh)) throw IllegalStateException("install id not stored")
            return fresh
        }
    }
}

/** The masked account label from register/heartbeat replies (`account.display`): shown only, never trusted for anything else. */
object AccountDisplay {
    private const val MAX = 120
    fun clean(raw: String?): String? {
        val s = raw?.filter { !it.isISOControl() }?.trim() ?: return null
        return s.takeIf { it.isNotEmpty() && it.length <= MAX }
    }
}

/** `https://host[:port]/pair#code=CODE`: the short pairing QR. The code is in the fragment so no server ever sees or logs it. */
data class QrUrl(val server: okhttp3.HttpUrl, val code: String) {
    companion object {
        private const val MAX_LEN = 300
        private val SHAPE = Regex("(?i)https://([^/?#@\\\\\\s]+)/pair#code=([A-Za-z0-9]{8})")

        /** null = this is not a URL payload (a `{...}` JSON QR for the old parser). Anything else that does not fit exactly throws. */
        fun parse(text: String): QrUrl? {
            val t = text.trim()
            if (t.startsWith("{")) return null
            val m = (if (t.length <= MAX_LEN) SHAPE.matchEntire(t) else null) ?: throw PairingFailure(PairingError.InvalidPayload, "That QR code is not a pairing code")
            val server = ServerUrl.fromHostInput(m.groupValues[1])
            return QrUrl(server, m.groupValues[2].uppercase())
        }
    }
}
