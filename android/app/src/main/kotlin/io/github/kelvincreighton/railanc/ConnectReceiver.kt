package io.github.kelvincreighton.railanc

import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Android sends this when any Bluetooth device connects or disconnects, even with RailANC closed. When it's the
 * chosen earbuds and auto-apply is on, it starts ApplyService and returns: the app then exits again.
 */
class ConnectReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val device = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java) ?: return
        val app = context.rail
        PairingLog.event(context, intent)
        if (!device.address.equals(app.store.address, ignoreCase = true)) return
        when (intent.action) {
            BluetoothDevice.ACTION_ACL_CONNECTED -> {
                app.earbuds.onConnected()
                // Encryption and pairing changes come just after the connect. Not with goAsync(): while a receiver is
                // unfinished Android holds back the app's next broadcasts, so a disconnect would arrive seconds late.
                app.scope.launch {
                    delay(5000)
                    PairingLog.snapshot(app, "5 s after connecting", always = true)
                }
                if (!app.store.autoApply.value) return
                // Android lets an app that receives this event start a service for a few seconds, linked or not
                // (Bluetooth's Util.getTempBroadcastOptions). The companion link is only the fallback.
                val started = ApplyService.start(context, "connect")
                val linked = CompanionLink.isLinked(context, device.address)
                app.logs.note("earbuds connected; " + (if (started) "applying" else "Android blocked the apply") + if (linked) "" else " (no companion link)")
                app.store.setStartBlocked(!started)
                if (started) ApplyService.clearBlocked(context) else ApplyService.notifyBlocked(context)
            }
            BluetoothDevice.ACTION_ACL_DISCONNECTED -> app.earbuds.onDisconnected()
        }
        ApplyTileService.refresh(context)
    }
}
