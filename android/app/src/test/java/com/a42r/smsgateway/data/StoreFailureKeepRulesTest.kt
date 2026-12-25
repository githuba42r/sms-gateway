package com.a42r.smsgateway.data

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Task 69 H2: R8 renames library classes in release (Tink's shaded InvalidProtocolBufferException became `D`), which silently broke
 * the self-heal's name match. Every library class [StoreFailure] recognises must be kept by name in proguard-rules.pro, and must be
 * recognised by class (not only by name).
 */
class StoreFailureKeepRulesTest {
    private val rules: List<String> by lazy {
        val f = File("proguard-rules.pro").takeIf { it.exists() } ?: File("app/proguard-rules.pro")
        f.readLines().map { it.substringBefore('#').trim() }.filter { it.isNotEmpty() }
    }

    @Test fun everyLibraryClassNameHasAKeepnamesRule() {
        val kept = rules.filter { it.startsWith("-keepnames class ") || it.startsWith("-keep class ") }
            .map { it.removePrefix("-keepnames class ").removePrefix("-keep class ").substringBefore(' ').substringBefore('{').trim() }.toSet()
        assertTrue(StoreFailure.LIBRARY_CLASS_NAMES.isNotEmpty())
        for (n in StoreFailure.LIBRARY_CLASS_NAMES) assertTrue("no -keepnames rule for $n in proguard-rules.pro", n in kept)
    }

    @Test fun throwableNamesAreKeptForReadableLogs() {
        assertTrue(rules.any { it == "-keepnames class * extends java.lang.Throwable" })
    }

    @Test fun theRealTinkExceptionIsDefinitiveByClass() {
        for (n in StoreFailure.LIBRARY_CLASS_NAMES) {
            val c = Class.forName(n)
            val e = c.getConstructor(String::class.java).newInstance("garbage keyset") as Throwable
            assertTrue(n, StoreFailure.isDefinitive(e))
            assertTrue(n, StoreFailure.isDefinitive(java.security.GeneralSecurityException("wrap", e)))
        }
    }

}
