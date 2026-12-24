package com.a42r.smsgateway.sms

/** SmsManager.RESULT_ERROR_* (literals so the JVM tests need no framework). Reasons are stable, non-sensitive strings. */
object SmsResultCodes {
    fun reason(code: Int): String = when (code) {
        1 -> "generic_failure"
        2 -> "radio_off"
        3 -> "null_pdu"
        4 -> "no_service"
        5 -> "limit_exceeded"
        6 -> "fdn_check_failure"
        7 -> "short_code_not_allowed"
        8 -> "short_code_never_allowed"
        else -> "error_$code"
    }
}
