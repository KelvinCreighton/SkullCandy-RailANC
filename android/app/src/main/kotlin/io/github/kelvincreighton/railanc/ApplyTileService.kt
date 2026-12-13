package io.github.kelvincreighton.railanc

import android.content.ComponentName
import android.content.Context
import android.graphics.drawable.Icon
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.text.format.DateUtils
import kotlinx.coroutines.launch

/** The Quick Settings tile "Earbud settings": one tap applies your settings. Uses nothing until tapped. */
class ApplyTileService : TileService() {
    override fun onStartListening() {
        val tile = qsTile ?: return
        val app = rail
        val last = app.store.last.value
        tile.label = "Earbud settings"
        tile.icon = Icon.createWithResource(this, R.drawable.ic_earbuds)
        tile.subtitle = when {
            app.earbuds.state.value.working != null -> "Applying…"
            last == null -> "Tap to apply"
            last.ok && System.currentTimeMillis() - last.time < 60_000 -> "Applied just now"
            last.ok -> "Applied " + DateUtils.getRelativeTimeSpanString(last.time, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)
            else -> "Last try failed: tap to retry"
        }
        tile.state = Tile.STATE_INACTIVE // a button, not an on/off switch
        tile.updateTile()
    }

    override fun onClick() {
        val app = rail
        qsTile?.let {
            it.subtitle = "Applying…"
            it.updateTile()
        }
        if (!ApplyService.start(this, "tile")) {
            // not allowed to start the service from here: do it directly while the tile is bound
            app.scope.launch {
                app.earbuds.apply("tile")
                refresh(this@ApplyTileService)
            }
        }
    }

    companion object {
        fun refresh(context: Context) {
            try {
                requestListeningState(context, ComponentName(context, ApplyTileService::class.java))
            } catch (_: Exception) {
            }
        }
    }
}
