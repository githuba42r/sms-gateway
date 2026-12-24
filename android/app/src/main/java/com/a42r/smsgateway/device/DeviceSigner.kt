package com.a42r.smsgateway.device

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import android.util.Log
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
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
        val pair = try { gen(strongBox = true) } catch (e: StrongBoxUnavailableException) {
            Log.i(TAG, "StrongBox unavailable, using TEE"); gen(strongBox = false)
        }
        return Pem.publicKey(pair.encoded)
    }

    private fun gen(strongBox: Boolean): java.security.PublicKey {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setIsStrongBoxBacked(strongBox)
            .build()
        val g = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        g.initialize(spec)
        Log.i(TAG, "generating device key strongBox=$strongBox")
        return g.generateKeyPair().public
    }

    override fun sign(data: ByteArray): String {
        val key = ks.getKey(alias, null) as? PrivateKey ?: error("device key missing")
        val s = Signature.getInstance("SHA256withECDSA").apply { initSign(key); update(data) }
        return Base64.getEncoder().encodeToString(s.sign())
    }

    override fun delete() { ks.takeIf { it.containsAlias(alias) }?.deleteEntry(alias) }
    override fun hasKey() = ks.containsAlias(alias)

    companion object { const val ALIAS = "gw-device"; private const val TAG = "GwKeys" }
}
