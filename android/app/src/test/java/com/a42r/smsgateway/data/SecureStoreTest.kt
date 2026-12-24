package com.a42r.smsgateway.data

import com.a42r.smsgateway.fcm.FcmOptions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.security.GeneralSecurityException
import javax.crypto.AEADBadTagException
import javax.xml.parsers.DocumentBuilderFactory

class SecureStoreTest {
    private val fcm = FcmOptions("p", "a", "k", "s")
    private val pairing = Pairing("d", "auth", "push", "https://sms.example.com", "PEM", fcm, "tok")

    /** A store whose backing medium is "encrypted with a lost key": operations throw until reset() is called. */
    private class Bad(val failOn: Set<String> = setOf("get", "put", "remove", "keys")) : KeyValueStore {
        private val m = LinkedHashMap<String, String>()
        override fun get(key: String): String? { if ("get" in failOn) throw AEADBadTagException("bad tag"); return m[key] }
        override fun put(key: String, value: String): Boolean { if ("put" in failOn) throw GeneralSecurityException("x"); m[key] = value; return true }
        override fun remove(key: String): Boolean { m.remove(key); return true }
        override fun keys(): Set<String> { if ("keys" in failOn) throw AEADBadTagException("bad tag"); return m.keys.toSet() }
    }

    @Test fun createFailureIsRecoveredByResetAndRecreate() {
        var creates = 0; var resets = 0
        val kv = RecoveringKv(create = { creates++; if (creates == 1) throw java.security.KeyStoreException("master key gone") else MemoryKv() }, reset = { resets++ })
        assertNull(kv.get("device_id"))
        assertEquals(1, resets); assertEquals(1, kv.recoveries)
        assertTrue(kv.put("a", "b")); assertEquals("b", kv.get("a"))
    }

    @Test fun readFailureResetsAndReturnsEmptyAndLaterWritesWork() {
        var n = 0
        val kv = RecoveringKv(create = { if (n++ == 0) Bad() else MemoryKv() }, reset = {})
        assertNull(kv.get("x"))
        assertTrue(kv.put("x", "y")); assertEquals("y", kv.get("x"))
    }

    @Test fun writeFailureRecoversAndRetriesOnce() {
        var n = 0
        val kv = RecoveringKv(create = { if (n++ == 0) Bad(setOf("put")) else MemoryKv() }, reset = {})
        assertTrue(kv.put("x", "y")); assertEquals("y", kv.get("x"))
    }

    @Test fun persistentFailureNeverThrowsAndReportsBroken() {
        val kv = RecoveringKv(create = { throw GeneralSecurityException("nope") }, reset = { throw IllegalStateException("reset failed too") })
        assertNull(kv.get("x")); assertFalse(kv.put("x", "y")); assertTrue(kv.keys().isEmpty()); assertFalse(kv.remove("x"))
    }

    @Test fun pairingStoreBecomesUnpairedAndExplainsAfterRecovery() {
        var n = 0
        val store = EncryptedPairingStore(RecoveringKv(create = { if (n++ == 0) Bad() else MemoryKv() }, reset = {},
            onRecovered = { it.put("last_error", EncryptedPairingStore.RESET_MESSAGE) }))
        assertNull(store.load())
        assertEquals(EncryptedPairingStore.RESET_MESSAGE, store.lastError)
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
