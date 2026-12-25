package com.a42r.smsgateway.auth

/**
 * What the sign-in notification contains (§5.1 "Notification"), as plain data so the redaction rules are JVM-tested:
 *  - channel `signin_requests` ("Sign-in requests", high importance: heads-up), category status, high priority;
 *  - title "Sign-in request", text "Tap to review a sign-in to <host>" (the host only: never the number, state, mobile, account or IP);
 *  - lock screen: VISIBILITY_PRIVATE with a public version that says only "Sign-in request";
 *  - tag = rid, timeout = time left until `exp`;
 *  - the tap opens the approval screen; ONE action, Deny. There is no approve action.
 */
data class AuthNotificationSpec(
    val channelId: String, val tag: String, val id: Int, val title: String, val text: String, val publicTitle: String,
    val timeoutMs: Long, val actions: List<Action>, val visibilityPrivate: Boolean, val highPriority: Boolean,
) {
    enum class Action { Deny }
}

object AuthNotificationPolicy {
    const val CHANNEL_ID = "signin_requests"
    /** One id for all sign-in notifications; the rid tag tells them apart. */
    const val NOTIFICATION_ID = 7301
    const val EXTRA_RID = "rid"

    /** null = already expired (nothing is shown). [text] is built from the host only. */
    fun spec(a: StoredAuth, host: String, nowMs: Long, title: String, text: (String) -> String): AuthNotificationSpec? {
        val left = a.exp * 1000 - nowMs
        if (left <= 0) return null
        return AuthNotificationSpec(CHANNEL_ID, a.rid, NOTIFICATION_ID, title, text(host), title, left, listOf(AuthNotificationSpec.Action.Deny),
            visibilityPrivate = true, highPriority = true)
    }

    /** A host name for display (from the paired server URL); anything odd becomes the generic word. */
    fun host(serverUrl: String?): String? = runCatching { java.net.URI(serverUrl ?: return null).host }.getOrNull()
        ?.takeIf { it.isNotBlank() && it.length <= 253 && it.all { c -> c.isLetterOrDigit() || c == '.' || c == '-' } }
}
