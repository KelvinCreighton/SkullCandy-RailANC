package io.github.kelvincreighton.railanc

import android.companion.AssociationInfo
import android.companion.AssociationRequest
import android.companion.BluetoothDeviceFilter
import android.companion.CompanionDeviceManager
import android.content.Context
import android.content.IntentSender
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executor

/**
 * The companion-device link: Android's one-time "Allow RailANC to manage …?" prompt. It is what lets RailANC
 * start its short apply when the earbuds connect while the app is closed. It doesn't keep anything running.
 */
object CompanionLink {
    fun isLinked(context: Context, address: String): Boolean {
        val cdm = context.getSystemService(CompanionDeviceManager::class.java) ?: return false
        return cdm.myAssociations.any { it.deviceMacAddress?.toString().equals(address, ignoreCase = true) }
    }

    /** Asks Android to link RailANC to the earbuds at [address]; [onPrompt] gets the system prompt to show. */
    fun link(context: Context, address: String, onPrompt: (IntentSender) -> Unit, onLinked: () -> Unit, onFailure: (String) -> Unit) {
        val cdm = context.getSystemService(CompanionDeviceManager::class.java) ?: return onFailure("this phone has no companion-device support")
        val request = AssociationRequest.Builder()
            .addDeviceFilter(BluetoothDeviceFilter.Builder().setAddress(address).build())
            .setSingleDevice(true)
            .build()
        val main = Executor { Handler(Looper.getMainLooper()).post(it) }
        cdm.associate(
            request, main,
            object : CompanionDeviceManager.Callback() {
                override fun onAssociationPending(intentSender: IntentSender) = onPrompt(intentSender)
                override fun onAssociationCreated(associationInfo: AssociationInfo) = onLinked()
                override fun onFailure(error: CharSequence?) = onFailure(error?.toString() ?: "Android refused the link")
            },
        )
    }
}
