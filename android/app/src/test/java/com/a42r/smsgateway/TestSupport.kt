package com.a42r.smsgateway

import com.a42r.smsgateway.data.MemoryKv
import com.a42r.smsgateway.device.DeviceSigner
import java.io.File
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** Loads the committed THROWAWAY test server key (never a real key). */
object TestServerKey {
    private fun pem(name: String) = TestServerKey::class.java.getResourceAsStream("/$name")!!.readBytes().toString(Charsets.US_ASCII)
    private fun der(pem: String) = Base64.getMimeDecoder().decode(pem.lines().filter { !it.startsWith("-----") }.joinToString(""))
    val publicPem: String get() = pem("test-server-pub.pem")
    fun sign(body: ByteArray): String {
        val key = KeyFactory.getInstance("RSA").generatePrivate(PKCS8EncodedKeySpec(der(pem("test-server-key-THROWAWAY.pem"))))
        val s = Signature.getInstance("SHA256withRSA").apply { initSign(key); update(body) }
        return Base64.getEncoder().encodeToString(s.sign())
    }
}

/** Real ECDSA signer over a fresh JCA key pair, so tests can verify what the app sent. */
class JcaTestSigner : DeviceSigner {
    val pair: KeyPair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
    override fun generate() = com.a42r.smsgateway.device.Pem.publicKey(pair.public.encoded)
    override fun sign(data: ByteArray): String =
        Base64.getEncoder().encodeToString(Signature.getInstance("SHA256withECDSA").apply { initSign(pair.private); update(data) }.sign())
    fun verify(data: ByteArray, sigB64: String) =
        Signature.getInstance("SHA256withECDSA").apply { initVerify(pair.public); update(data) }.verify(Base64.getDecoder().decode(sigB64))
    override fun delete() {}
    override fun hasKey() = true
}

/** Mirror of the server's seal_doorbell with knobs to produce malformed doorbells. */
object DoorbellSealer {
    fun iv(key: ByteArray, pushId: String): ByteArray =
        Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, "HmacSHA256")) }.doFinal(pushId.toByteArray()).copyOf(12)

    fun plain(json: String, lengthPrefix: Int? = null, pad: ByteArray.() -> Unit = {}): ByteArray {
        val body = json.toByteArray()
        val out = ByteArray(512)
        val n = lengthPrefix ?: body.size
        out[0] = (n shr 8).toByte(); out[1] = n.toByte()
        body.copyInto(out, 2)
        out.pad()
        return out
    }

    fun seal(key: ByteArray, ivBytes: ByteArray, plain: ByteArray): Pair<String, String> {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, ivBytes)) }
        val e = Base64.getEncoder()
        return e.encodeToString(c.doFinal(plain)) to e.encodeToString(ivBytes)
    }

    fun json(type: String = "send", pushId: String = "push-1", serverUrl: String = "https://sms.example.com", v: Int = 1) =
        """{"challenge_key":"ck","push_id":"$pushId","server_url":"$serverUrl","type":"$type","v":$v}"""

    fun doorbell(key: ByteArray, json: String): Map<String, String> {
        val id = Regex("\"push_id\":\"([^\"]*)\"").find(json)!!.groupValues[1]
        val (p, i) = seal(key, iv(key, id), plain(json))
        return mapOf("p" to p, "i" to i)
    }
}

fun vectorsFile(): File = File("../../docs/test-vectors.json").takeIf { it.exists() } ?: File("docs/test-vectors.json")
fun memKv() = MemoryKv()
