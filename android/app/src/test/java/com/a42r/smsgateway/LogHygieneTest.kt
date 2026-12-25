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

    /** Task 17: inbound SMS content (sender, body, keys) never reaches logcat, and nothing is printed. */
    @Test fun inboundCodeLogsOnlyCountsAndCodes() {
        val bad = Regex("(?i)(address|body|sender|\\.key\\b|\\bkeys?\\b|text|originat|pdu|\\$\\{?it\\b|\\$\\{?m\\b|\\$\\{?row|\\$\\{?item)")
        val names = listOf("sms/SmsReceiver.kt", "sms/SmsPdu.kt", "sms/InboundOutbox.kt", "sms/InboundUploader.kt", "sms/HistorySync.kt",
            "sms/AndroidSmsSource.kt", "sms/InboundStatus.kt", "sms/InboundIntake.kt", "db/Outbox.kt", "work/InboundUploadWorker.kt", "work/HistorySyncWorker.kt")
        for (n in names) {
            val f = File(root, n); assertTrue("missing $n", f.exists())
            val src = f.readText()
            assertTrue("$n must not print", !Regex("println|printStackTrace|Timber").containsMatchIn(src))
            src.lines().filter { Regex("\\bLog\\.[a-z]\\(").containsMatchIn(it) }.forEach {
                assertTrue("$n logs: $it", !bad.containsMatchIn(it.substringAfter("(")))
            }
        }
    }

    /** MMS: text, subjects, attachment names, addresses, keys and bytes never reach logcat; log lines carry counts and codes only. */
    @Test fun mmsCodeLogsOnlyCountsAndCodes() {
        val bad = Regex("(?i)(address|body|sender|subject|\\.key\\b|\\bkeys?\\b|text|\\bname\\b|\\.to\\b|bytes|pdu|attachment|part|\\$\\{?it\\b|\\$\\{?m\\b|\\$\\{?row|\\$\\{?item|\\$\\{?p\\b)")
        val files = File(root, "mms").listFiles { f -> f.extension == "kt" }!!.toList() + File(root, "work/MmsWorkers.kt")
        assertTrue(files.size >= 12)
        for (f in files) {
            val src = f.readText()
            assertTrue("${f.name} must not print", !Regex("println|printStackTrace|Timber").containsMatchIn(src))
            src.lines().filter { Regex("\\bLog\\.[a-z]\\(").containsMatchIn(it) }.forEach {
                assertTrue("${f.name} logs: $it", !bad.containsMatchIn(it.substringAfter("(")))
            }
        }
    }

    /** Phone sign-in (spec §5.1 "Logs", tag GwAuth): only the rid's first 6 characters, the outcome and error classes. Never `n`, `st`,
     *  `m`, the account, the IP/UA, the host or a body. */
    @Test fun phoneAuthCodeLogsOnlyShortRidsAndOutcomes() {
        val bad = Regex("(?i)(\\.n\\b|\\bn\\b\\}|\\.st\\b|\\.m\\b|\\.aid|account|mobile|\\.ip\\b|\\.ua\\b|host|serverUrl|body|choices|chosen|state\\b|\\$\\{?it\\b|\\$\\{?ring\\}|\\$\\{?a\\}|\\$\\{?rec\\})")
        val files = File(root, "auth").listFiles { f -> f.extension == "kt" }!!.toList() + File(root, "doorbell/DoorbellProcessor.kt")
        assertTrue(files.size >= 8)
        for (f in files) {
            val src = f.readText()
            assertTrue("${f.name} must not print", !Regex("println|printStackTrace|Timber").containsMatchIn(src))
            src.lines().filter { Regex("\\bLog\\.[a-z]\\(").containsMatchIn(it) }.forEach { line ->
                assertTrue("${f.name} logs: $line", !bad.containsMatchIn(line.substringAfter("(")))
                // every rid in a log line is shortened
                if (Regex("\\brid\\b").containsMatchIn(line.substringAfter("("))) assertTrue("${f.name} full rid: $line", line.contains("short("))
            }
        }
    }
}
