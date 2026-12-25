package com.a42r.smsgateway.notice

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.a42r.smsgateway.MainActivity
import com.a42r.smsgateway.R

/**
 * The number-conflict notice (Task 74b): a normal-priority notification on its own "Account notices" channel (default importance:
 * no heads-up, the user can silence the channel alone). The tap opens the app's main (status) screen, which shows the same line as
 * a banner until dismissed. Without POST_NOTIFICATIONS (Android 13+) or with notifications off nothing is posted; the banner is
 * there when the app is opened.
 */
class AndroidNoticeNotifier(private val context: Context, private val serverUrl: () -> String?) : NoticeNotifier {
    private val nm get() = NotificationManagerCompat.from(context)

    private fun ensureChannel() {
        val ch = NotificationChannel(AccountNotice.CHANNEL_ID, context.getString(R.string.notice_channel_name), NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = context.getString(R.string.notice_channel_desc)
        }
        context.getSystemService(NotificationManager::class.java)?.createNotificationChannel(ch)
    }

    override fun show(n: Notice) {
        if (!nm.areNotificationsEnabled()) return
        ensureChannel()
        val host = AccountNotice.host(serverUrl())
        val text = if (host == null) context.getString(R.string.notice_number_conflict_generic) else context.getString(R.string.notice_number_conflict, host)
        val open = PendingIntent.getActivity(context, AccountNotice.REQUEST_CODE,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(context, AccountNotice.CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(context.getString(R.string.notice_number_conflict_title))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setAutoCancel(true)
            .setContentIntent(open)
            .build()
        try { nm.notify(AccountNotice.NOTIFICATION_ID, notification) } catch (e: SecurityException) { /* permission revoked meanwhile: the banner covers it */ }
    }
}
