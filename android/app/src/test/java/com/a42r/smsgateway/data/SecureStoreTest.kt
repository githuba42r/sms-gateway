package com.a42r.smsgateway.data

import com.a42r.smsgateway.fcm.FcmOptions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

class SecureStoreTest {
    private val fcm = FcmOptions("p", "a", "k", "s")
    private val pairing = Pairing("d", "auth", "push", "https://sms.example.com", "PEM", fcm, "tok")

    /** Records writes and lets a test fail them. */
    private class Rec(val inner: KeyValueStore = MemoryKv()) : KeyValueStore by inner {
        val puts = mutableListOf<String>(); val removes = mutableListOf<String>(); var failPuts = false
        var onPut: () -> Unit = {}
        override fun put(key: String, value: String): Boolean { onPut(); puts += key; return if (failPuts) false else inner.put(key, value) }
        override fun remove(key: String): Boolean { removes += key; return inner.remove(key) }
    }

    @Test fun saveIsOneWriteWithoutClearingFirst() {
        val kv = Rec(); val store = EncryptedPairingStore(kv)
        store.save(pairing)
        assertEquals(listOf("pairing"), kv.puts); assertTrue(kv.removes.none { it == "pairing" })
        kv.puts.clear()
        store.save(pairing.copy(deviceId = "d2"))
        assertEquals(listOf("pairing"), kv.puts)
        assertEquals("d2", store.load()!!.deviceId)
    }

    @Test fun failedSaveLeavesTheOldPairingIntact() {
        val kv = Rec(); val store = EncryptedPairingStore(kv); store.save(pairing)
        kv.failPuts = true
        assertTrue(runCatching { store.save(pairing.copy(deviceAuth = "new")) }.isFailure)
        assertEquals(pairing, store.load())
    }

    @Test fun aConcurrentReaderNeverSeesUnpairedDuringASave() {
        val kv = Rec(); val store = EncryptedPairingStore(kv); store.save(pairing)
        val seen = mutableListOf<Pairing?>()
        kv.onPut = { seen += store.load() }
        store.save(pairing.copy(fcmToken = "tok2"))
        assertTrue(seen.isNotEmpty()); assertTrue(seen.all { it != null })
    }

    @Test fun updateFcmTokenWritesOneKeyAndOnlyForTheSameDevice() {
        val kv = Rec(); val store = EncryptedPairingStore(kv); store.save(pairing); kv.puts.clear()
        assertTrue(store.updateFcmToken("d", "tok9"))
        assertEquals(listOf("pairing"), kv.puts)
        assertEquals("tok9", store.load()!!.fcmToken); assertEquals(pairing.copy(fcmToken = "tok9"), store.load())
        assertFalse(store.updateFcmToken("other-device", "tokX"))
        assertEquals("tok9", store.load()!!.fcmToken)
        kv.failPuts = true
        assertFalse(store.updateFcmToken("d", "tokY")); assertEquals("tok9", store.load()!!.fcmToken)
    }

    @Test fun legacyMultiKeyPairingStillLoadsAndIsRewrittenAsOneBlob() {
        val kv = MemoryKv()
        mapOf("device_auth" to "auth", "push_key" to "push", "server_url" to "https://sms.example.com", "server_pk" to "PEM",
            "fcm_project" to "p", "fcm_app" to "a", "fcm_key" to "k", "fcm_sender" to "s", "fcm_token" to "tok", "device_id" to "d")
            .forEach { (k, v) -> kv.put(k, v) }
        val store = EncryptedPairingStore(kv)
        assertEquals(pairing, store.load())
        assertTrue(store.updateFcmToken("d", "tok2"))
        assertEquals(pairing.copy(fcmToken = "tok2"), store.load())
        assertNull(kv.get("device_id"))                         // legacy keys dropped once the blob is written
    }

    @Test fun storageAvailabilityIsExposed() {
        val down = object : KeyValueStore by MemoryKv() { override val available = false }
        assertFalse(EncryptedPairingStore(down).available)
        assertTrue(EncryptedPairingStore(MemoryKv()).available)
    }

    @Test fun pairingRoundTripIncludingRegisteredFcmToken() {
        val store = EncryptedPairingStore(MemoryKv())
        store.save(pairing)
        assertEquals(pairing, store.load())
        store.save(pairing.copy(fcmToken = "tok2")); assertEquals("tok2", store.load()!!.fcmToken)
        store.clear(); assertNull(store.load())
    }

    @Test fun partialSaveIsNotAPairing() {
        val kv = MemoryKv(); kv.put("device_auth", "x"); kv.put("push_key", "y")
        assertNull(EncryptedPairingStore(kv).load())
    }

    @Test fun pairingWithoutFcmOptionsOrTokenLoads() {
        val store = EncryptedPairingStore(MemoryKv()); store.save(pairing.copy(fcm = null, fcmToken = null))
        assertNull(store.load()!!.fcm); assertNull(store.load()!!.fcmToken)
    }

    // ---- backup rules ----
    private fun res(name: String) = (File("src/main/res/xml/$name").takeIf { it.exists() } ?: File("app/src/main/res/xml/$name"))
    private val domains = setOf("root", "file", "database", "sharedpref", "external", "device_root", "device_file", "device_database", "device_sharedpref")

    private fun excluded(el: org.w3c.dom.Element) = (0 until el.getElementsByTagName("exclude").length)
        .map { el.getElementsByTagName("exclude").item(it) as org.w3c.dom.Element }.map { it.getAttribute("domain") }.toSet()

    @Test fun dataExtractionRulesExcludeEverythingFromCloudBackupAndDeviceTransfer() {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(res("data_extraction_rules.xml"))
        for (section in listOf("cloud-backup", "device-transfer")) {
            val el = doc.getElementsByTagName(section).item(0) as org.w3c.dom.Element
            assertNotNull(section, el)
            assertEquals(section, domains, excluded(el))
            assertEquals(0, el.getElementsByTagName("include").length)
        }
    }

    @Test fun fullBackupContentExcludesEverythingForApi30AndBelow() {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(res("backup_rules.xml"))
        assertEquals(domains, excluded(doc.documentElement))
    }

    @Test fun manifestKeepsBackupOffAndPointsToTheRules() {
        val m = (File("src/main/AndroidManifest.xml").takeIf { it.exists() } ?: File("app/src/main/AndroidManifest.xml")).readText()
        assertTrue(m.contains("android:allowBackup=\"false\""))
        assertTrue(m.contains("android:dataExtractionRules=\"@xml/data_extraction_rules\""))
        assertTrue(m.contains("android:fullBackupContent=\"@xml/backup_rules\""))
    }
}
