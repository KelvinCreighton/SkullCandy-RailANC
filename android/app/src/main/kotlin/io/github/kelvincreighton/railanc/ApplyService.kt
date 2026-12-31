package io.github.kelvincreighton.railanc

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import io.github.kelvincreighton.railanc.ui.MainActivity
import kotlinx.coroutines.launch

/**
 * Applies the profile, as a short foreground service. Android requires a notification for one, but RailANC doesn't ask
 * for the permission to show it: results and problems are on the screen and the tile only. Started when the earbuds
 * connect (ConnectReceiver) or from the tile. Nothing runs in between.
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
            }
            ApplyTileService.refresh(this@ApplyService)
            try {
                if (r.ok) app.earbuds.serveSecondEarbud()
            } catch (e: Exception) {
                app.logs.note("looking for the second earbud failed: ${e.javaClass.simpleName}: ${e.message}")
            }
            ApplyTileService.refresh(this@ApplyService)
            if (stopSelfResult(startId)) stopForeground(STOP_FOREGROUND_REMOVE) // unless a newer connect needs the service
        }
        return START_NOT_STICKY
    }

    companion object {
        private const val EXTRA_TRIGGER = "trigger"
        private const val NOTIFY_APPLYING = 1

        /** Starts an apply. Returns false when Android doesn't allow a start from the background right now. */
        fun start(context: Context, trigger: String): Boolean = try {
            context.startForegroundService(Intent(context, ApplyService::class.java).putExtra(EXTRA_TRIGGER, trigger))
            true
        } catch (e: RuntimeException) { // ForegroundServiceStartNotAllowedException, or a SecurityException
            context.rail.logs.note("Android did not allow the apply to start ($trigger): ${e.javaClass.simpleName}: ${e.message}")
            false
        }

        private fun openApp(context: Context): PendingIntent = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )

        private fun progress(context: Context): Notification =
            Notification.Builder(context, RailApp.CHANNEL_APPLY)
                .setSmallIcon(R.drawable.ic_earbuds)
                .setContentTitle("Applying your earbud settings…")
                .setContentIntent(openApp(context))
                .setOngoing(true)
                .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED)
                .build()
    }
}
