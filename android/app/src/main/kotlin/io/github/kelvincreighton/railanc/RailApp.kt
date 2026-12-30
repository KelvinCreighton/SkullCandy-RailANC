package io.github.kelvincreighton.railanc

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob

/** Holds the one Store, Logs and Earbuds controller the whole app shares. Nothing here runs by itself. */
class RailApp : Application() {
    /** Work that must finish even when the screen closes (an apply, a write). A surprise error is logged, never a crash. */
    val scope = CoroutineScope(
        SupervisorJob() + Dispatchers.Default + CoroutineExceptionHandler { _, e ->
            logs.note("unexpected error: ${e.javaClass.simpleName}: ${e.message}")
        },
    )
    lateinit var store: Store
        private set
    lateinit var logs: Logs
        private set
    lateinit var earbuds: Earbuds
        private set

    override fun onCreate() {
        super.onCreate()
        store = Store(this)
        logs = Logs(this)
        earbuds = Earbuds(this, store, logs, scope)
        PairingLog.listen(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_APPLY, "Applying settings", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Shown for a few seconds while your settings are sent to the earbuds"
                setShowBadge(false)
            },
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_PROBLEMS, "Problems", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "When your settings could not be applied"
            },
        )
    }

    companion object {
        const val CHANNEL_APPLY = "apply"
        const val CHANNEL_PROBLEMS = "problems"
    }
}

val Context.rail: RailApp get() = applicationContext as RailApp
