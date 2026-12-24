package com.a42r.smsgateway

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Task 47: no secret-bearing identifiers reach logcat from the new code. */
class LogHygieneTest {
    private val root = File("src/main/java/com/a42r/smsgateway").takeIf { it.exists() } ?: File("app/src/main/java/com/a42r/smsgateway")

    @Test fun hardwareIdAndQrCodeNeverLogged() {
        val src = File(root, "pairing/HardwareId.kt").readText()
        assertTrue("HardwareId.kt must not log", !Regex("Log\\.|println|logger", RegexOption.IGNORE_CASE).containsMatchIn(src))
    }

    @Test fun deviceGoneAndRepositoryLogsAreContentFree() {
        val bad = Regex("(?i)(deviceAuth|pushKey|androidId|hardwareId|install_?id|\\.code\\b|serverUrl)")
        for (f in listOf("net/GatewayApi.kt", "pairing/PairingRepository.kt", "pairing/PairingSession.kt", "doorbell/DoorbellProcessor.kt")) {
            File(root, f).readLines().filter { Regex("\\bLog\\.[a-z]\\(").containsMatchIn(it) }.forEach {
                assertTrue("$f logs: $it", !bad.containsMatchIn(it.substringAfter("(")))
            }
        }
    }

    /** Task 42: contact names, numbers and labels never reach logcat (log lines in contacts/ may only carry counts). */
    @Test fun contactsCodeLogsOnlyCounts() {
        val bad = Regex("(?i)(\\.name|\\.number|numbers|label|displayName|lookupKey|\\bid\\b|\\bc\\b|contact\\)|\\$\\{?it\\b)")
        val files = File(root, "contacts").listFiles { f -> f.extension == "kt" }!!.toList() + File(root, "work/ContactsSyncWorker.kt")
        assertTrue(files.size >= 5)
        for (f in files) f.readLines().filter { Regex("\\bLog\\.[a-z]\\(").containsMatchIn(it) }.forEach {
            assertTrue("${f.name} logs: $it", !bad.containsMatchIn(it.substringAfter("(")))
        }
    }

    @Test fun contactsCodeNeverPrintsOrWritesContactContent() {
        for (f in File(root, "contacts").listFiles { x -> x.extension == "kt" }!!) {
            assertTrue("${f.name} must not println", !Regex("println|printStackTrace|Timber").containsMatchIn(f.readText()))
        }
    }
}
