package com.a42r.smsgateway.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.GeneralSecurityException
import java.security.KeyStoreException
import java.security.ProviderException
import java.security.UnrecoverableKeyException
import javax.crypto.AEADBadTagException

/** Stands in for protobuf's exception (matched by simple name, as Tink shades/relocates protobuf). */
class InvalidProtocolBufferException(msg: String) : java.io.IOException(msg)

/**
 * A fake Android Keystore + EncryptedSharedPreferences that behaves like the real pair where it matters: a master key is created
 * when its alias is absent, a file's keyset is wrapped by the key that existed when the file was created, and opening the file
 * after that key was deleted/replaced fails with AEADBadTagException. An already-open handle keeps working (the real Tink keyset
 * handle lives in memory), which is exactly what hid the shared-alias cascade until the next cold start.
 */
class FakeKeystore : SecureBackend {
    var unlocked = true
    var openError: Exception? = null
    val keys = mutableMapOf<String, Int>()
    private var gen = 0
    class F(val alias: String, val keyGen: Int, val data: LinkedHashMap<String, String> = LinkedHashMap(), var garbage: Boolean = false)
    val files = mutableMapOf<String, F>()
    val log = mutableListOf<String>()

    override fun isUserUnlocked() = unlocked
    override fun exists(file: String) = file in files
    override fun open(file: String, alias: String): KeyValueStore {
        openError?.let { throw it }
        val k = keys.getOrPut(alias) { ++gen }
        val f = files.getOrPut(file) { F(alias, k) }
        if (f.garbage) throw InvalidProtocolBufferException("garbage keyset")
        if (f.alias != alias || f.keyGen != k) throw AEADBadTagException("keyset wrapped by another key")
        val m = f.data
        return object : KeyValueStore {
            override fun get(key: String) = m[key]
            override fun put(key: String, value: String): Boolean { m[key] = value; return true }
            override fun remove(key: String): Boolean { m.remove(key); return true }
            override fun keys() = m.keys.toSet()
        }
    }
    override fun deleteFile(file: String) { log += "deleteFile:$file"; files.remove(file) }
    override fun deleteKey(alias: String) { log += "deleteKey:$alias"; keys.remove(alias) }

    /** Writes a store the way the OLD code did (shared default alias, no marker). */
    fun legacy(file: String, alias: String, vararg kv: Pair<String, String>) { open(file, alias).apply { kv.forEach { put(it.first, it.second) } } }
}

class SecureKvTest {
    private val ks = FakeKeystore()
    private val legacyAlias = "_androidx_security_master_key_"
    private val resets = mutableListOf<String>()
    private var clock = 0L

    private fun store(name: String, legacy: Boolean = true) = SecureKv(ks, SecureKv.fileFor(name), SecureKv.aliasFor(name),
        legacyFile = if (legacy) name else null, legacyAlias = if (legacy) legacyAlias else null,
        onReset = { resets += name }, nowMs = { clock })

    // ---- the cascade that unpaired the S25 ----

    /** Reproduces the old design (both stores on ONE alias, reset deletes it): every cold start breaks the other store. */
    @Test fun sharedAliasDesignPingPongsForeverWhichIsTheBug() {
        fun old(name: String) = SecureKv(ks, name, legacyAlias, onReset = { resets += name })
        old("p").put("device_id", "d"); old("l").put("cfg", "1")
        ks.files["p"]!!.garbage = true                       // one corrupted store...
        old("p").get("x"); old("l").get("x")                  // ...cold start 1: p resets (deletes shared key), so l resets too
        repeat(3) { old("p").get("x"); old("l").get("x") }    // cold starts 2-4: still resetting
        assertTrue("shared alias keeps resetting: $resets", resets.size >= 5)
    }

    @Test fun perStoreKeysResetOnlyTheCorruptedStoreAndNeverCascadeAcrossColdStarts() {
        store("gw_pairing").put("pairing", "P"); store("gw_limits").put("cfg.hour", "5")
        ks.files[SecureKv.fileFor("gw_pairing")]!!.garbage = true
        assertNull(store("gw_pairing").get("pairing"))                 // definitive corruption: this store is reset
        assertEquals(listOf("gw_pairing"), resets)
        assertEquals("5", store("gw_limits").get("cfg.hour"))           // limits untouched (tightened limits survive)
        assertFalse(ks.log.contains("deleteKey:${SecureKv.aliasFor("gw_limits")}"))
        repeat(5) { store("gw_pairing").get("x"); store("gw_limits").get("x") }   // further cold starts / reinstalls
        assertEquals(listOf("gw_pairing"), resets)
        store("gw_pairing").put("pairing", "P2"); assertEquals("P2", store("gw_pairing").get("pairing"))
    }

    @Test fun limitsResetDoesNotTouchThePairing() {
        store("gw_pairing").put("pairing", "P"); store("gw_limits").put("cfg.hour", "5")
        ks.keys.remove(SecureKv.aliasFor("gw_limits"))                  // e.g. its key was invalidated
        assertNull(store("gw_limits").get("cfg.hour"))
        assertEquals("P", store("gw_pairing").get("pairing"))
        assertEquals(listOf("gw_limits"), resets)
    }

    @Test fun repeatColdStartsOfAHealthyStoreNeverReset() {
        store("gw_pairing").put("pairing", "P")
        repeat(10) { assertEquals("P", store("gw_pairing").get("pairing")) }
        assertTrue(resets.isEmpty()); assertTrue(ks.log.none { it.startsWith("delete") })
    }

    // ---- transient failures never delete ----

    @Test fun transientKeystoreFailureIsUnavailableAndDeletesNothing() {
        store("gw_pairing").put("pairing", "P")
        ks.openError = ProviderException("keystore busy", KeyStoreException("system error"))
        val s = store("gw_pairing")
        assertNull(s.get("pairing")); assertFalse(s.put("a", "b")); assertFalse(s.available)
        assertEquals(StoreStatus.Unavailable, s.status)
        assertTrue(ks.log.isEmpty()); assertTrue(resets.isEmpty())
        ks.openError = null
        assertNull(s.get("pairing"))                                     // within the retry window: still unavailable
        clock += 31_000
        assertEquals("P", s.get("pairing")); assertEquals(StoreStatus.Ok, s.status)
    }

    @Test fun aeadWrappedInATransientKeystoreErrorIsStillTransient() {
        assertFalse(StoreFailure.isDefinitive(KeyStoreException("binder", AEADBadTagException("x"))))
        assertFalse(StoreFailure.isDefinitive(ProviderException("x")))
        assertFalse(StoreFailure.isDefinitive(IllegalStateException("user is locked")))
        assertFalse(StoreFailure.isDefinitive(RuntimeException("whatever")))
        assertFalse(StoreFailure.isDefinitive(GeneralSecurityException("something else")))
    }

    /** Seen on the S25: Android Keystore AES-GCM reports a tag mismatch as AEADBadTagException CAUSED BY android.security.KeyStoreException. */
    @Test fun aeadCausedByAKeystoreVerificationErrorIsDefinitive() {
        val e = AEADBadTagException("tag"); e.initCause(KeyStoreException("Signature/MAC verification failed"))
        assertTrue(StoreFailure.isDefinitive(e))
        assertTrue(StoreFailure.isDefinitive(SecurityException("Could not decrypt value", e)))
    }

    @Test fun theOutermostClassifiedExceptionDecides() {
        assertFalse(StoreFailure.isDefinitive(ProviderException("keystore", AEADBadTagException("x"))))
        assertFalse(StoreFailure.isDefinitive(RuntimeException("wrapper", KeyStoreException("busy", AEADBadTagException("x")))))
        assertTrue(StoreFailure.isDefinitive(RuntimeException("wrapper", AEADBadTagException("x").apply { initCause(ProviderException("y")) })))
    }

    @Test fun definitiveFailuresAreRecognisedThroughWrappers() {
        assertTrue(StoreFailure.isDefinitive(AEADBadTagException("tag")))
        assertTrue(StoreFailure.isDefinitive(SecurityException("Could not decrypt value", AEADBadTagException("tag"))))
        assertTrue(StoreFailure.isDefinitive(InvalidProtocolBufferException("garbage")))
        assertTrue(StoreFailure.isDefinitive(UnrecoverableKeyException("gone")))
        assertTrue(StoreFailure.isDefinitive(GeneralSecurityException("invalid keyset, corrupted key material")))
    }

    @Test fun lockedUserIsUnavailableWithoutTouchingFiles() {
        store("gw_pairing").put("pairing", "P")
        ks.unlocked = false
        val s = store("gw_pairing")
        assertNull(s.get("pairing")); assertFalse(s.available); assertTrue(ks.log.isEmpty())
        ks.unlocked = true
        assertEquals("P", s.get("pairing"))                              // no cooldown for the lock check
    }

    @Test fun transientFailureDuringUseDoesNotReset() {
        val s = store("gw_pairing", legacy = false); s.put("a", "1")
        val inner = ks.files[SecureKv.fileFor("gw_pairing")]!!
        val broken = SecureKv(object : SecureBackend by ks {
            override fun open(file: String, alias: String): KeyValueStore = object : KeyValueStore {
                override fun get(key: String): String? = throw ProviderException("binder died")
                override fun put(key: String, value: String) = false
                override fun remove(key: String) = false
                override fun keys(): Set<String> = throw ProviderException("binder died")
            }
            override fun exists(file: String) = true
        }, SecureKv.fileFor("gw_pairing"), SecureKv.aliasFor("gw_pairing"), onReset = { resets += "x" })
        assertNull(broken.get("a"))
        assertTrue(resets.isEmpty()); assertEquals("1", inner.data["a"])
    }

    @Test fun definitiveFailureDuringUseResetsAndRetriesOnce() {
        var first = true
        val s = SecureKv(object : SecureBackend by ks {
            override fun open(file: String, alias: String): KeyValueStore {
                val real = ks.open(file, alias)
                if (!first) return real
                first = false
                return object : KeyValueStore by real { override fun get(key: String): String? = if (key == SecureKv.MARKER) "2" else throw SecurityException("Could not decrypt value", AEADBadTagException("x")) }
            }
        }, "f", "f_mk", onReset = { resets += "f" })
        assertNull(s.get("a"))
        assertEquals(listOf("f"), resets)
        assertTrue(s.put("a", "b")); assertEquals("b", s.get("a"))
    }

    // ---- migration from the shared alias ----

    @Test fun legacyStoreIsMigratedWithoutLosingData() {
        ks.legacy("gw_pairing", legacyAlias, "device_id" to "d1", "device_auth" to "A")
        ks.legacy("gw_limits", legacyAlias, "cfg.hour" to "7")
        val p = store("gw_pairing"); val l = store("gw_limits")
        assertEquals("d1", p.get("device_id")); assertEquals("A", p.get("device_auth"))
        assertEquals("7", l.get("cfg.hour"))
        assertTrue(resets.isEmpty())
        assertFalse(ks.exists("gw_pairing")); assertFalse(ks.exists("gw_limits"))      // legacy files dropped after the copy
        assertFalse(ks.log.any { it.startsWith("deleteKey") })                          // no key deleted by a migration
        assertEquals(setOf("device_id", "device_auth"), store("gw_pairing").keys())   // marker hidden
    }

    @Test fun unreadableLegacyStoreStartsEmptyButDoesNotBreakTheOtherLegacyStore() {
        ks.legacy("gw_limits", legacyAlias, "cfg.hour" to "7")
        ks.legacy("gw_pairing", legacyAlias, "device_id" to "d1")
        ks.files["gw_pairing"]!!.garbage = true
        assertNull(store("gw_pairing").get("device_id"))
        assertEquals(listOf("gw_pairing"), resets)
        assertEquals("7", store("gw_limits").get("cfg.hour"))                         // shared legacy key kept
    }

    @Test fun legacyStoreWhoseSharedKeyWasReplacedIsReportedOnceThenStable() {
        ks.legacy("gw_pairing", legacyAlias, "device_id" to "d1")
        ks.keys.remove(legacyAlias)                                                     // the old cascade already deleted its key
        assertNull(store("gw_pairing").get("device_id"))
        repeat(3) { store("gw_pairing").get("x") }
        assertEquals(listOf("gw_pairing"), resets)
    }

    @Test fun transientFailureReadingTheLegacyStoreKeepsItForLater() {
        ks.legacy("gw_pairing", legacyAlias, "device_id" to "d1")
        ks.openError = KeyStoreException("busy")
        val s = store("gw_pairing")
        assertNull(s.get("device_id")); assertTrue(ks.exists("gw_pairing")); assertTrue(resets.isEmpty())
        ks.openError = null; clock += 60_000
        assertEquals("d1", s.get("device_id"))
    }

    @Test fun tornMigrationIsRedoneFromTheLegacyFile() {
        ks.legacy("gw_pairing", legacyAlias, "device_id" to "d1", "device_auth" to "A")
        ks.open(SecureKv.fileFor("gw_pairing"), SecureKv.aliasFor("gw_pairing")).put("device_id", "d1")   // copy died before the marker
        assertEquals("A", store("gw_pairing").get("device_auth"))
        assertTrue(resets.isEmpty())
    }

    @Test fun freshInstallCreatesAnEmptyStore() {
        val s = store("gw_pairing")
        assertNull(s.get("x")); assertTrue(s.put("x", "y")); assertEquals("y", store("gw_pairing").get("x"))
        assertTrue(resets.isEmpty())
    }

    /** Task 69 M5: `opened` never opens the store (the receiver path asks it before deciding whether to open). */
    @Test fun openedIsFalseUntilFirstUseAndNeverOpens() {
        val s = store("p", legacy = false)
        assertFalse(s.opened); assertFalse(s.opened); assertTrue(ks.files.isEmpty())
        s.put("a", "1"); assertTrue(s.opened)
    }
}
