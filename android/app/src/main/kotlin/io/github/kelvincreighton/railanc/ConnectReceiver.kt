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
                // stay a moment: encryption and pairing changes come just after the connect
                val pending = goAsync()
                app.scope.launch {
                    try {
                        delay(8000)
                        PairingLog.snapshot(context, "8 s after connecting", always = true)
                    } finally {
                        pending.finish()
                    }
                }
                if (!app.store.autoApply.value) return
                if (!CompanionLink.isLinked(context, device.address)) {
                    app.logs.note("earbuds connected, but RailANC isn't linked to them as companion app; not applying")
                    ApplyService.notifyUnlinked(context)
                    return
                }
                app.logs.note("earbuds connected; applying")
                ApplyService.start(context, "connect")
            }
            BluetoothDevice.ACTION_ACL_DISCONNECTED -> app.earbuds.onDisconnected()
        }
        ApplyTileService.refresh(context)
    }
}
