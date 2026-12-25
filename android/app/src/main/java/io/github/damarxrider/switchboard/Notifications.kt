package io.github.damarxrider.switchboard

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent

object Notifications {
    private const val CHANNEL_MESSAGES = "messages"
    private const val CHANNEL_CONNECTION = "connection"
    private const val GROUP = "board"
    const val ID_STATUS = 1
    private const val ID_LOGGED_OUT = 2
    private const val ID_SUMMARY = 3
    private const val ID_CERTIFICATE = 4
    private const val ID_UPDATE = 5
    // PendingIntent request codes for the fixed screens; message ids use their own.
    private const val REQUEST_SETTINGS = -1
    private const val REQUEST_RECHECK = -2
    private const val REQUEST_UPDATE = -3
    // Message notifications use the message id, offset past the fixed ids above.
    private const val ID_MESSAGE_BASE = 1000

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_MESSAGES, context.getString(R.string.channel_messages), NotificationManager.IMPORTANCE_HIGH)
                .apply { description = context.getString(R.string.channel_messages_desc) },
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_CONNECTION, context.getString(R.string.channel_connection), NotificationManager.IMPORTANCE_MIN)
                .apply {
                    description = context.getString(R.string.channel_connection_desc)
                    setShowBadge(false)
                },
        )
    }

    /** Opens the app; with a message id, at that message (the web UI's #/m/<id> route). */
    private fun openApp(context: Context, messageId: Long?): PendingIntent {
        val intent = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        if (messageId != null) intent.putExtra(MainActivity.EXTRA_MESSAGE_ID, messageId)
        val requestCode = messageId?.toInt() ?: 0
        return PendingIntent.getActivity(
            context, requestCode, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun openSettings(context: Context): PendingIntent = PendingIntent.getActivity(
        context, REQUEST_SETTINGS,
        Intent(context, SettingsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    fun status(context: Context, text: String): Notification =
        Notification.Builder(context, CHANNEL_CONNECTION)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setShowWhen(false)
            .setContentIntent(openApp(context, null))
            .addAction(Notification.Action.Builder(null, context.getString(R.string.settings), openSettings(context)).build())
            .build()

    /** The board answers with a certificate other than the one the owner trusted. */
    fun certificateChanged(context: Context) {
        val intent = Intent(context, SetupActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra(SetupActivity.EXTRA_RECHECK, true)
        context.getSystemService(NotificationManager::class.java).notify(
            ID_CERTIFICATE,
            Notification.Builder(context, CHANNEL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(context.getString(R.string.certificate_changed_title))
                .setContentText(context.getString(R.string.certificate_changed_text))
                .setStyle(Notification.BigTextStyle().bigText(context.getString(R.string.certificate_changed_text)))
                .setAutoCancel(true)
                .setContentIntent(
                    PendingIntent.getActivity(context, REQUEST_RECHECK, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE),
                )
                .build(),
        )
    }

    fun clearCertificateChanged(context: Context) {
        context.getSystemService(NotificationManager::class.java).cancel(ID_CERTIFICATE)
    }

    /** An update needs the owner. Opens [confirm], Android's own install dialog, or else the settings. */
    fun update(context: Context, text: String, confirm: Intent? = null) {
        val open = confirm?.let {
            PendingIntent.getActivity(
                context, REQUEST_UPDATE, it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }
        context.getSystemService(NotificationManager::class.java).notify(
            ID_UPDATE,
            Notification.Builder(context, CHANNEL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(context.getString(R.string.update_title))
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setContentIntent(open ?: openSettings(context))
                .build(),
        )
    }

    fun clearUpdate(context: Context) {
        context.getSystemService(NotificationManager::class.java).cancel(ID_UPDATE)
    }

    fun updateStatus(context: Context, text: String) {
        context.getSystemService(NotificationManager::class.java).notify(ID_STATUS, status(context, text))
    }

    fun message(context: Context, item: InboxItem) {
        val nm = context.getSystemService(NotificationManager::class.java)
        val text = Inbox.text(item)
        nm.notify(
            (ID_MESSAGE_BASE + item.id).toInt(),
            Notification.Builder(context, CHANNEL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(Inbox.title(item))
                .setContentText(text.lineSequence().firstOrNull { it.isNotBlank() } ?: text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setGroup(GROUP)
                .setAutoCancel(true)
                .setContentIntent(openApp(context, item.id))
                .build(),
        )
    }

    /** Android bundles a group only when it has a summary; shown from two messages on. */
    fun summary(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        val count = nm.activeNotifications.count { it.id >= ID_MESSAGE_BASE }
        if (count < 2) return
        nm.notify(
            ID_SUMMARY,
            Notification.Builder(context, CHANNEL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(context.getString(R.string.more_messages, count))
                .setGroup(GROUP)
                .setGroupSummary(true)
                .setGroupAlertBehavior(Notification.GROUP_ALERT_CHILDREN)
                .setAutoCancel(true)
                .setContentIntent(openApp(context, null))
                .build(),
        )
    }

    fun loggedOut(context: Context) {
        context.getSystemService(NotificationManager::class.java).notify(
            ID_LOGGED_OUT,
            Notification.Builder(context, CHANNEL_MESSAGES)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(context.getString(R.string.logged_out_title))
                .setContentText(context.getString(R.string.logged_out_text))
                .setAutoCancel(true)
                .setContentIntent(openApp(context, null))
                .build(),
        )
    }

    fun clearLoggedOut(context: Context) {
        context.getSystemService(NotificationManager::class.java).cancel(ID_LOGGED_OUT)
    }
}
