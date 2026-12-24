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
}
