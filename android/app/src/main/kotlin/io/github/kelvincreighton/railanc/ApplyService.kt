package io.github.kelvincreighton.railanc

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import io.github.kelvincreighton.railanc.ui.MainActivity
import kotlinx.coroutines.launch

/**
 * Applies the profile, as a short foreground service: Android shows "Applying your earbud settings…" for the few
 * seconds it takes, then the service stops and the notification goes away. Started when the earbuds connect
 * (ConnectReceiver), from the tile, or from the "tap to retry" notification. Nothing runs in between.
 */
class ApplyService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val trigger = intent?.getStringExtra(EXTRA_TRIGGER) ?: "connect"
        startForeground(NOTIFY_APPLYING, progress(this), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        val app = rail
        app.scope.launch {
            val r = try {
                app.earbuds.applyAfterConnect(trigger)
            } catch (e: Exception) {
                app.logs.note("apply failed unexpectedly: ${e.javaClass.simpleName}: ${e.message}")
                LastResult(System.currentTimeMillis(), false, "Something went wrong (see Share log)", trigger)
            } finally {
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf(startId)
            }
            val nm = getSystemService(NotificationManager::class.java)
            if (r.ok) nm.cancel(NOTIFY_PROBLEM) else if (trigger != "screen") nm.notify(NOTIFY_PROBLEM, problem(this@ApplyService, r.text))
            ApplyTileService.refresh(this@ApplyService)
        }
        return START_NOT_STICKY
    }

    companion object {
        private const val EXTRA_TRIGGER = "trigger"
        private const val NOTIFY_APPLYING = 1
        private const val NOTIFY_PROBLEM = 2
        private const val NOTIFY_UNLINKED = 3

        /** Starts an apply. Returns false when Android doesn't allow a start from the background right now. */
        fun start(context: Context, trigger: String): Boolean = try {
            context.startForegroundService(Intent(context, ApplyService::class.java).putExtra(EXTRA_TRIGGER, trigger))
            true
        } catch (e: IllegalStateException) { // ForegroundServiceStartNotAllowedException is one
            context.rail.logs.note("Android did not allow the apply to start ($trigger): ${e.javaClass.simpleName}")
            false
        }

        private fun openApp(context: Context): PendingIntent = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )

        /** Auto-apply is on but Android dropped the companion link (forgetting or re-pairing the earbuds does that). */
        fun notifyUnlinked(context: Context) {
            val text = "Android no longer links RailANC to the earbuds, so your settings aren't sent. Tap, then choose Link again."
            context.getSystemService(NotificationManager::class.java).notify(
                NOTIFY_UNLINKED,
                Notification.Builder(context, RailApp.CHANNEL_PROBLEMS)
                    .setSmallIcon(R.drawable.ic_earbuds)
                    .setContentTitle("Auto-apply has stopped working")
                    .setContentText(text)
                    .setStyle(Notification.BigTextStyle().bigText(text))
                    .setContentIntent(openApp(context))
                    .setOnlyAlertOnce(true)
                    .setAutoCancel(true)
                    .build(),
            )
        }

        fun clearUnlinked(context: Context) = context.getSystemService(NotificationManager::class.java).cancel(NOTIFY_UNLINKED)

        private fun progress(context: Context): Notification =
            Notification.Builder(context, RailApp.CHANNEL_APPLY)
                .setSmallIcon(R.drawable.ic_earbuds)
                .setContentTitle("Applying your earbud settings…")
                .setContentIntent(openApp(context))
                .setOngoing(true)
                .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
                .build()

        private fun problem(context: Context, reason: String): Notification {
            val text = reason.trimEnd('.') + ". Tap to retry."
            val retry = PendingIntent.getForegroundService(
                context, 1, Intent(context, ApplyService::class.java).putExtra(EXTRA_TRIGGER, "retry"),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            return Notification.Builder(context, RailApp.CHANNEL_PROBLEMS)
                .setSmallIcon(R.drawable.ic_earbuds)
                .setContentTitle("Couldn't apply your earbud settings")
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setContentIntent(retry)
                .addAction(Notification.Action.Builder(null, "Open RailANC", openApp(context)).build())
                .setAutoCancel(true)
                .build()
        }
    }
}
