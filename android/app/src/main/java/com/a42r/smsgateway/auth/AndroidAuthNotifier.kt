package com.a42r.smsgateway.auth

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.a42r.smsgateway.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * Posts the redacted sign-in notification built by [AuthNotificationPolicy]. Without POST_NOTIFICATIONS (Android 13+) or with the
 * app's notifications off nothing is posted: the request then shows when the app is opened (`GET /device/auth/pending`).
 * No full-screen intent (limited to calling/alarm apps on Android 14+): heads-up via the high-importance channel.
 */
class AndroidAuthNotifier(private val context: Context, private val serverUrl: () -> String?) : AuthNotifier {
    private val nm get() = NotificationManagerCompat.from(context)

    fun ensureChannel() {
        val ch = NotificationChannel(AuthNotificationPolicy.CHANNEL_ID, context.getString(R.string.signin_channel_name), NotificationManager.IMPORTANCE_HIGH).apply {
            description = context.getString(R.string.signin_channel_desc)
            lockscreenVisibility = android.app.Notification.VISIBILITY_PRIVATE
        }
        context.getSystemService(NotificationManager::class.java)?.createNotificationChannel(ch)
    }

    override fun show(a: StoredAuth) {
        if (!nm.areNotificationsEnabled()) return
        ensureChannel()
        val title = context.getString(R.string.signin_notif_title)
        val host = AuthNotificationPolicy.host(serverUrl())
        val spec = AuthNotificationPolicy.spec(a, host ?: "", System.currentTimeMillis(), title) { h ->
            if (h.isEmpty()) context.getString(R.string.signin_notif_text_generic) else context.getString(R.string.signin_notif_text, h)
        } ?: return
        val open = PendingIntent.getActivity(context, a.rid.hashCode(), ApprovalActivity.intent(context, a.rid),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val deny = PendingIntent.getBroadcast(context, a.rid.hashCode(), AuthDenyReceiver.intent(context, a.rid),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val public = NotificationCompat.Builder(context, spec.channelId)
            .setSmallIcon(android.R.drawable.ic_lock_lock).setContentTitle(spec.publicTitle).build()
        val n = NotificationCompat.Builder(context, spec.channelId)
            .setSmallIcon(android.R.drawable.ic_lock_lock)
            .setContentTitle(spec.title).setContentText(spec.text)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setPublicVersion(public)
            .setTimeoutAfter(spec.timeoutMs)
            .setOnlyAlertOnce(true)
            .setAutoCancel(false)
            .setContentIntent(open)
            .apply { if (AuthNotificationSpec.Action.Deny in spec.actions) addAction(0, context.getString(R.string.signin_deny), deny) }
            .build()
        try { nm.notify(spec.tag, spec.id, n) } catch (e: SecurityException) { /* permission revoked meanwhile: the app-open path covers it */ }
    }

    override fun cancel(rid: String) { runCatching { nm.cancel(rid, AuthNotificationPolicy.NOTIFICATION_ID) } }

    override fun cancelAll() {
        runCatching {
            context.getSystemService(NotificationManager::class.java)?.activeNotifications
                ?.filter { it.id == AuthNotificationPolicy.NOTIFICATION_ID }?.forEach { nm.cancel(it.tag, it.id) }
        }
    }
}

/** The notification's Deny action: posts a deny (`declined`, uv=false) for the stored ring. Not exported; explicit intents only. */
class AuthDenyReceiver : android.content.BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val rid = intent.getStringExtra(AuthNotificationPolicy.EXTRA_RID)?.takeIf { AuthRingParser.ID.matches(it) } ?: return
        val pending = goAsync()
        val ep = dagger.hilt.android.EntryPointAccessors.fromApplication(context.applicationContext, com.a42r.smsgateway.work.GatewayEntryPoint::class.java)
        com.a42r.smsgateway.di.AppModule.appScope.launch(Dispatchers.IO) { try { ep.authDeny().deny(rid) } finally { pending.finish() } }
    }

    companion object {
        const val ACTION = "com.a42r.smsgateway.action.SIGNIN_DENY"
        fun intent(c: Context, rid: String): Intent =
            Intent(c, AuthDenyReceiver::class.java).setAction(ACTION).putExtra(AuthNotificationPolicy.EXTRA_RID, rid)
    }
}
