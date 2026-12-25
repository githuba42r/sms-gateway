package com.a42r.smsgateway.device

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import android.util.Log
import androidx.annotation.RequiresApi
import java.security.GeneralSecurityException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.ProviderException
import java.security.PublicKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64

/** Non-exportable device key (EC P-256). Used for registration and for signing every device API call. */
interface DeviceSigner {
    /** Create (replacing any old) key pair; returns the public key as SPKI PEM. */
    fun generate(): String
    /** ECDSA-SHA256 (DER) over [data], standard base64. */
    fun sign(data: ByteArray): String
    fun delete()
    fun hasKey(): Boolean
    /**
     * Checks that a key CAN be generated here (a throwaway key under a separate alias, deleted again) without touching the device key,
     * so a pairing never wipes a working pairing for a phone whose Keystore cannot make the new key. Throws on failure.
     */
    fun preflight() {}
}

object Pem {
    fun publicKey(spkiDer: ByteArray): String =
        "-----BEGIN PUBLIC KEY-----\n" +
            Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(spkiDer) +
            "\n-----END PUBLIC KEY-----\n"
}

class AndroidKeystoreSigner(private val alias: String = ALIAS) : DeviceSigner {
    private val ks: KeyStore get() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    override fun generate(): String {
        delete()
        return Pem.publicKey(genBest(alias).encoded)
    }

    /** A TEE key under [PROBE_ALIAS], deleted at once (TEE only: a StrongBox failure falls back to the TEE in [generate] anyway). */
    override fun preflight() {
        try { gen(PROBE_ALIAS, strongBox = false) } finally { runCatching { ks.let { if (it.containsAlias(PROBE_ALIAS)) it.deleteEntry(PROBE_ALIAS) } } }
    }

    /** StrongBox (setIsStrongBoxBacked, StrongBoxUnavailableException) exists from API 28 only: never touched below it (minSdk 26). */
    private fun genBest(alias: String): PublicKey =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) genPreferStrongBox(alias) else gen(alias, strongBox = false)

    @RequiresApi(Build.VERSION_CODES.P)
    private fun genPreferStrongBox(alias: String): PublicKey = try { gen(alias, strongBox = true) }
        catch (e: StrongBoxUnavailableException) { Log.i(TAG, "StrongBox unavailable, using TEE"); gen(alias, strongBox = false) }
        // OEMs report a busy or absent StrongBox as a ProviderException (or another keystore error): the TEE key is just as usable here.
        catch (e: ProviderException) { Log.i(TAG, "StrongBox keygen failed (${e.javaClass.simpleName}), using TEE"); gen(alias, strongBox = false) }
        catch (e: GeneralSecurityException) { Log.i(TAG, "StrongBox keygen failed (${e.javaClass.simpleName}), using TEE"); gen(alias, strongBox = false) }

    private fun gen(alias: String, strongBox: Boolean): PublicKey {
        val b = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) b.setIsStrongBoxBacked(true)
        val g = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        g.initialize(b.build())
        if (alias != PROBE_ALIAS) Log.i(TAG, "generating device key strongBox=$strongBox")
        return g.generateKeyPair().public
    }

    override fun sign(data: ByteArray): String {
        val key = ks.getKey(alias, null) as? PrivateKey ?: error("device key missing")
        val s = Signature.getInstance("SHA256withECDSA").apply { initSign(key); update(data) }
        return Base64.getEncoder().encodeToString(s.sign())
    }

    override fun delete() { ks.takeIf { it.containsAlias(alias) }?.deleteEntry(alias) }
    override fun hasKey() = ks.containsAlias(alias)

    companion object { const val ALIAS = "gw-device"; private const val PROBE_ALIAS = "gw-device-probe"; private const val TAG = "GwKeys" }
}
