package com.a42r.smsgateway.data

import android.util.Log

/**
 * The Android pieces behind an encrypted store (EncryptedSharedPreferences files and Android Keystore master keys), behind an
 * interface so the alias / migration / reset rules in [SecureKv] are unit-testable with a fake keystore.
 */
interface SecureBackend {
    /** False before the first unlock after boot (Direct Boot): credential-encrypted storage and auth-bound keys are not usable. */
    fun isUserUnlocked(): Boolean
    fun exists(file: String): Boolean
    /** Opens (creating it if needed) the encrypted prefs [file] whose Tink keysets are wrapped by the Keystore key [alias] (created if absent). */
    fun open(file: String, alias: String): KeyValueStore
    fun deleteFile(file: String)
    fun deleteKey(alias: String)
}

/**
 * Decides whether a failure means the stored data can never be read again (reset is the only way forward) or may be transient
 * (Keystore daemon busy after boot, binder errors, user still locked): then nothing may be deleted.
 *
 * Definitive: the keyset or a value fails authentication with the current key (AEADBadTagException), the keyset bytes are garbage
 * (InvalidProtocolBufferException, Tink "invalid keyset"/"corrupted"), the Keystore key is permanently invalid or unrecoverable.
 * Transient: KeyStoreException, ProviderException, RemoteException, a locked user, anything unknown.
 * The OUTERMOST exception of either kind in the cause chain decides: Android Keystore reports a GCM tag mismatch as an
 * AEADBadTagException caused by android.security.KeyStoreException (definitive), while a KeyStoreException or ProviderException
 * that wraps a decryption error means the Keystore itself failed (transient). Unknown failures never delete data.
 *
 * Release builds are minified: R8 renames LIBRARY classes (Tink's shaded protobuf InvalidProtocolBufferException became `D`), so a
 * library class is matched by reference ([LIBRARY_TYPES], `is`) AND its name is kept by `-keepnames` in proguard-rules.pro
 * ([LIBRARY_CLASS_NAMES], pinned by a test). Name matching remains only for framework classes (never renamed: they live in the OS)
 * and for the hidden ones the app cannot reference (android.security.KeyStoreException, KeyStoreConnectException).
 */
object StoreFailure {
    /** Framework (boot classpath) class names: R8 never renames them. */
    private val DEFINITIVE = setOf("AEADBadTagException", "KeyPermanentlyInvalidatedException", "UnrecoverableKeyException")
    private val TRANSIENT = setOf("KeyStoreException", "ProviderException", "RemoteException", "DeadObjectException", "DeadSystemException",
        "TransactionTooLargeException", "UserNotAuthenticatedException", "KeyStoreConnectException")

    /**
     * Library classes bundled into the APK (renamed by R8 unless kept). Each must have a `-keepnames class <name>` rule (pinned by
     * StoreFailureKeepRulesTest). They are matched by class (isInstance; Tink is a runtime-only dependency of security-crypto, so the
     * class is loaded by its literal name, which R8 also rewrites if it ever renames it) and by simple name.
     */
    val LIBRARY_CLASS_NAMES: List<String> = listOf("com.google.crypto.tink.shaded.protobuf.InvalidProtocolBufferException")
    private val LIBRARY_TYPES: List<Class<*>> = listOfNotNull(
        runCatching { Class.forName("com.google.crypto.tink.shaded.protobuf.InvalidProtocolBufferException") }.getOrNull(),
    )
    private val LIBRARY_SIMPLE = LIBRARY_CLASS_NAMES.map { it.substringAfterLast('.') }.toSet()

    fun isDefinitive(e: Throwable): Boolean {
        for (t in chain(e)) {
            if (isTransient(t)) return false
            if (isDefinitiveType(t)) return true
        }
        return false
    }

    /** Class names of the cause chain (no messages: they could carry data), for logs. */
    fun describe(e: Throwable): String = chain(e).joinToString(" <- ") { it.javaClass.simpleName }

    private fun chain(e: Throwable) = generateSequence(e) { it.cause?.takeIf { c -> c !== it } }.take(12).toList()
    private fun names(t: Throwable) = generateSequence<Class<*>>(t.javaClass) { it.superclass }.map { it.simpleName }.toList()
    private fun isTransient(t: Throwable) = names(t).any { it in TRANSIENT } ||
        (t is IllegalStateException && t.message.orEmpty().lowercase().let { "locked" in it || "unlock" in it })
    private fun isDefinitiveType(t: Throwable) = LIBRARY_TYPES.any { it.isInstance(t) } ||
        names(t).any { it in DEFINITIVE || it in LIBRARY_SIMPLE } ||
        (t.javaClass == java.security.GeneralSecurityException::class.java && t.message.orEmpty().let { "invalid keyset" in it || "corrupted" in it })
}

/** What happened to a store in this process (shown in the UI). */
enum class StoreStatus { Ok, Unavailable, Reset }

/**
 * One encrypted store with its OWN Keystore master key [alias] (never shared, so resetting one store can never make another
 * unreadable). Created lazily on first use; never throws.
 *
 * - Definitive corruption ([StoreFailure.isDefinitive]): this store's file and this store's key only are deleted, an empty store is
 *   created and [onReset] is called once (the UI tells the user).
 * - Anything else, or the user is still locked: the store is [StoreStatus.Unavailable] (reads empty, writes fail) and NOTHING is
 *   deleted; it is retried at most every [retryMs].
 * - Migration: if [file] does not exist yet but [legacyFile] (written by older versions under the shared [legacyAlias]) does, the
 *   legacy store is read first and its entries copied; the new store is only valid once its completion marker is written, and the
 *   legacy file is deleted only after that. The legacy key is never deleted here (another legacy store may still need it).
 */
class SecureKv(
    private val backend: SecureBackend,
    private val file: String,
    private val alias: String,
    private val legacyFile: String? = null,
    private val legacyAlias: String? = null,
    private val onReset: (why: String) -> Unit = {},
    private val nowMs: () -> Long = { System.nanoTime() / 1_000_000 },
    private val retryMs: Long = 30_000,
) : KeyValueStore {
    private val lock = Any()
    private var delegate: KeyValueStore? = null
    private var unavailableUntil = Long.MIN_VALUE
    var status: StoreStatus = StoreStatus.Ok
        private set
    var resets = 0
        private set

    override val available: Boolean get() = synchronized(lock) { open() != null }
    override val opened: Boolean get() = synchronized(lock) { delegate != null }

    private fun open(): KeyValueStore? {
        delegate?.let { return it }
        if (unavailableUntil != Long.MIN_VALUE && nowMs() < unavailableUntil) return null
        if (!safeUnlocked()) return unavailable("user locked", null, cooldown = false)
        return try {
            openOrMigrate().also { delegate = it; unavailableUntil = Long.MIN_VALUE; if (status == StoreStatus.Unavailable) status = StoreStatus.Ok }
        } catch (e: Exception) {
            if (StoreFailure.isDefinitive(e)) reset("open", e) else unavailable("open", e)
        }
    }

    private fun safeUnlocked() = try { backend.isUserUnlocked() } catch (e: Exception) { false }

    private fun openOrMigrate(): KeyValueStore {
        if (backend.exists(file)) {
            val kv = backend.open(file, alias)
            if (kv.get(MARKER) != null) return kv
            // A torn first create or torn migration: legacy data (if any) is still there, so start this file again.
            if (legacyFile == null || !backend.exists(legacyFile)) { check(kv.put(MARKER, "2")) { "marker write failed" }; return kv }
            backend.deleteFile(file)
        }
        if (legacyFile != null && legacyAlias != null && backend.exists(legacyFile)) return migrate(legacyFile, legacyAlias)
        return backend.open(file, alias).also { check(it.put(MARKER, "2")) { "marker write failed" } }
    }

    private fun migrate(oldFile: String, oldAlias: String): KeyValueStore {
        val old = try { backend.open(oldFile, oldAlias).let { kv -> kv.keys().associateWith { kv.get(it) } } } catch (e: Exception) {
            if (!StoreFailure.isDefinitive(e)) throw e        // transient: keep the legacy file, try again later
            // The old data was already unreadable (e.g. its shared key was replaced): nothing to keep. Drop only the old FILE.
            Log.w(TAG, "legacy secure storage $oldFile unreadable (${StoreFailure.describe(e)}); starting empty")
            backend.deleteFile(oldFile)
            val fresh = backend.open(file, alias).also { check(it.put(MARKER, "2")) { "marker write failed" } }
            noteReset("migrate", e)
            return fresh
        }
        val kv = backend.open(file, alias)
        for ((k, v) in old) if (v != null) check(kv.put(k, v)) { "migration write failed" }
        check(kv.put(MARKER, "2")) { "marker write failed" }
        backend.deleteFile(oldFile)
        Log.i(TAG, "secure storage migrated to a per-store key ($file)")
        return kv
    }

    private fun reset(where: String, e: Exception): KeyValueStore? {
        delegate = null
        try { backend.deleteFile(file) } catch (r: Exception) { Log.w(TAG, "reset: delete file failed: ${r.javaClass.simpleName}") }
        try { backend.deleteKey(alias) } catch (r: Exception) { Log.w(TAG, "reset: delete key failed: ${r.javaClass.simpleName}") }
        // If an old-format copy still exists it is migrated now (its data is not lost); otherwise the store starts empty.
        val legacyLeft = legacyFile != null && try { backend.exists(legacyFile) } catch (_: Exception) { false }
        val before = resets
        return try {
            openOrMigrate().also { delegate = it; if (!legacyLeft && resets == before) noteReset(where, e) }
        } catch (e2: Exception) {
            noteReset(where, e)
            unavailable("after reset", e2)
        }
    }

    private fun noteReset(where: String, e: Exception) {
        resets++; status = StoreStatus.Reset
        Log.w(TAG, "secure storage $file unreadable ($where: ${StoreFailure.describe(e)}); reset (only this store)")
        try { onReset("$where: ${e.javaClass.simpleName}") } catch (_: Exception) {}
    }

    private fun unavailable(where: String, e: Exception?, cooldown: Boolean = true): KeyValueStore? {
        if (status != StoreStatus.Reset) status = StoreStatus.Unavailable
        unavailableUntil = if (cooldown) nowMs() + retryMs else Long.MIN_VALUE
        Log.w(TAG, "secure storage $file unavailable ($where${e?.let { ": " + StoreFailure.describe(it) } ?: ""}); nothing deleted")
        return null
    }

    private fun <T> op(onFail: T, f: (KeyValueStore) -> T): T = synchronized(lock) {
        val kv = open() ?: return onFail
        try { f(kv) } catch (e: Exception) {
            if (!StoreFailure.isDefinitive(e)) { Log.w(TAG, "secure storage $file op failed (${StoreFailure.describe(e)}); nothing deleted"); return onFail }
            val fresh = reset("use", e) ?: return onFail
            try { f(fresh) } catch (e2: Exception) { onFail }
        }
    }

    override fun get(key: String): String? = op(null) { it.get(key) }
    override fun put(key: String, value: String): Boolean = op(false) { it.put(key, value) }
    override fun remove(key: String): Boolean = op(false) { it.remove(key) }
    override fun keys(): Set<String> = op(emptySet()) { kv -> kv.keys().filterNot { it.startsWith(INTERNAL) }.toSet() }

    companion object {
        private const val TAG = "GwSecure"
        private const val INTERNAL = "_gw_"
        /** Written last when a store is created or migrated: a file without it is torn and is rebuilt. */
        const val MARKER = "_gw_v"
        fun fileFor(name: String) = "${name}_v2"
        fun aliasFor(name: String) = "${name}_mk"
    }
}
