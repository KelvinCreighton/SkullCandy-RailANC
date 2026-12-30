package io.github.kelvincreighton.railanc

import android.annotation.SuppressLint
import android.bluetooth.BluetoothA2dp
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothHeadset
import android.bluetooth.BluetoothProfile
import android.companion.CompanionDeviceManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.util.Base64
import io.github.kelvincreighton.railanc.core.PairingMemory
import io.github.kelvincreighton.railanc.core.fingerprint
import java.security.SecureRandom

/**
 * A diary of the earbuds' pairing, to find out which side forgets it: what Android announces (key missing, pairing
 * requests, pairing gained or lost, encryption), what Android holds at each connect and disconnect, and what each
 * earbud remembers. Addresses and keys never appear, only fingerprints made with a salt that stays on this phone.
 *
 * Android starts a closed app for some of these events only (key missing, pairing request, connect, disconnect).
 * The others arrive while RailANC happens to be running, so every snapshot is compared with the previous one: a
 * change that wasn't announced still shows up at the next event.
 */
@SuppressLint("MissingPermission") // reads go through ask(), which reports a missing permission as such
object PairingLog {
    // Hidden in the SDK: BluetoothDevice.EXTRA_UNBOND_REASON and its values
    private const val EXTRA_UNBOND_REASON = "android.bluetooth.device.extra.REASON"
    private val UNBOND = mapOf(
        1 to "authentication failed", 2 to "authentication rejected", 3 to "cancelled", 4 to "the earbuds went away",
        5 to "discovery in progress", 6 to "timed out", 7 to "too many attempts", 8 to "cancelled by the earbuds",
        9 to "removed on this phone (forgotten, or replaced)",
    )
    private val LOSS = mapOf(
        0 to "unknown", 1 to "the earbuds rejected this phone's key", 2 to "the earbuds asked to pair as if new",
        3 to "LE encryption failed", 4 to "LE: the earbuds asked to pair as if new",
    )
    private val BOND = mapOf(10 to "not paired", 11 to "pairing", 12 to "paired")
    private val PROFILE = mapOf(0 to "disconnected", 1 to "connecting", 2 to "connected", 3 to "disconnecting")
    private val CONTEXT = mapOf(0 to "normal", 1 to "needs approval", 2 to "Android re-pairing by itself after a lost key")

    private fun prefs(context: Context) = context.getSharedPreferences("pairing", Context.MODE_PRIVATE)

    @Synchronized
    fun salt(context: Context): ByteArray {
        prefs(context).getString("salt", null)?.let { return Base64.decode(it, Base64.NO_WRAP) }
        val s = ByteArray(16).also { SecureRandom().nextBytes(it) }
        prefs(context).edit().putString("salt", Base64.encodeToString(s, Base64.NO_WRAP)).apply()
        return s
    }

    private fun <T> ask(what: () -> T): String = try {
        what().toString()
    } catch (e: Exception) {
        "? (${e.javaClass.simpleName})"
    }

    private fun name(context: Context, d: BluetoothDevice) = "earbuds#" + fingerprint(salt(context), d.address.toByteArray()).take(4)

    /** The chosen earbuds, or anything called Rail: after a re-pair they could show up differently. */
    private fun isOurs(context: Context, d: BluetoothDevice): Boolean =
        d.address.equals(context.rail.store.address, ignoreCase = true) || (Bt.hasPermission(context) && try {
            Bt.isRail(d)
        } catch (_: SecurityException) {
            false
        })

    /** Writes down one Bluetooth event if it is about the earbuds (or about Bluetooth itself). Never throws. */
    fun event(context: Context, intent: Intent) {
        try {
            val logs = context.rail.logs
            if (intent.action == BluetoothAdapter.ACTION_STATE_CHANGED) {
                when (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1)) {
                    BluetoothAdapter.STATE_ON -> logs.pairing("Bluetooth turned on")
                    BluetoothAdapter.STATE_OFF -> logs.pairing("Bluetooth turned off")
                }
                return
            }
            val d = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java) ?: return
            if (!isOurs(context, d)) return
            fun int(key: String, none: Int = -1) = intent.getIntExtra(key, none)
            val text = when (intent.action) {
                BluetoothDevice.ACTION_ACL_CONNECTED -> "connected (transport ${int(BluetoothDevice.EXTRA_TRANSPORT)})"
                BluetoothDevice.ACTION_ACL_DISCONNECTED -> "disconnected (transport ${int(BluetoothDevice.EXTRA_TRANSPORT)})"
                KEY_MISSING -> "KEY MISSING: the pairing no longer works. Reason: " +
                    int("android.bluetooth.device.extra.BOND_LOSS_REASON", 0).let { "$it ${LOSS[it] ?: ""}" }
                BluetoothDevice.ACTION_PAIRING_REQUEST -> "PAIRING REQUEST (" +
                    int("android.bluetooth.device.extra.PAIRING_CONTEXT").let { CONTEXT[it] ?: "context $it" } +
                    ", variant ${int(BluetoothDevice.EXTRA_PAIRING_VARIANT)})"
                BluetoothDevice.ACTION_BOND_STATE_CHANGED -> {
                    val now = int(BluetoothDevice.EXTRA_BOND_STATE)
                    val was = int(BluetoothDevice.EXTRA_PREVIOUS_BOND_STATE)
                    "PAIRING CHANGED: ${BOND[was] ?: was} -> ${BOND[now] ?: now}" +
                        if (now == BluetoothDevice.BOND_NONE) int(EXTRA_UNBOND_REASON).let { ". Reason: $it ${UNBOND[it] ?: ""}" } else ""
                }
                ENCRYPTION -> "encryption ${if (intent.getBooleanExtra("android.bluetooth.device.extra.ENCRYPTION_ENABLED", false)) "on" else "OFF"}" +
                    " (status ${int("android.bluetooth.device.extra.ENCRYPTION_STATUS")}" +
                    ", key size ${int("android.bluetooth.device.extra.KEY_SIZE")}" +
                    ", algorithm ${int("android.bluetooth.device.extra.EXTRA_ENCRYPTION_ALGORITHM")})"
                BluetoothA2dp.ACTION_CONNECTION_STATE_CHANGED -> "music link " + int(BluetoothProfile.EXTRA_STATE).let { PROFILE[it] ?: it }
                BluetoothHeadset.ACTION_CONNECTION_STATE_CHANGED -> "call link " + int(BluetoothProfile.EXTRA_STATE).let { PROFILE[it] ?: it }
                else -> return
            }
            logs.pairing("${name(context, d)} $text")
            snapshot(context, "after that")
        } catch (e: Exception) {
            context.rail.logs.pairing("could not write down ${intent.action}: ${e.javaClass.simpleName}")
        }
    }

    /** What Android holds right now. Written only when it differs from the last time, or when [always]. */
    @Synchronized
    fun snapshot(context: Context, why: String, always: Boolean = false) {
        val logs = context.rail.logs
        val address = context.rail.store.address
        if (!Bt.hasPermission(context) || !Bt.isOn(context)) {
            if (always) logs.pairing("$why: Bluetooth is off or not allowed")
            return
        }
        val rails = try {
            Bt.paired(context).filter { Bt.isRail(it) || it.address.equals(address, ignoreCase = true) }
        } catch (e: SecurityException) {
            return logs.pairing("$why: Android refused the paired list")
        }
        val links = ask {
            context.getSystemService(CompanionDeviceManager::class.java).myAssociations
                .joinToString(",", "[", "]") { a -> if (a.deviceMacAddress?.toString().equals(address, ignoreCase = true)) "earbuds" else "other" }
        }
        val state = (if (rails.isEmpty()) "NOT in Android's paired list" else rails.joinToString("; ") {
            "${name(context, it)} ${ask { BOND[it.bondState] }}${if (it.address.equals(address, ignoreCase = true)) "" else " (not the chosen ones)"}"
        }) + "; companion links $links"
        val p = prefs(context)
        val before = p.getString("state", null)
        if (state != before) {
            logs.pairing("$why: ANDROID NOW HAS: $state" + (before?.let { "   (before: $it)" } ?: ""))
            p.edit().putString("state", state).apply()
        } else if (always) {
            logs.pairing("$why: unchanged: $state")
        }
        if (always && Build.VERSION.SDK_INT >= 37) {
            for (d in rails) {
                logs.pairing(
                    "  ${name(context, d)} pairing ${ask { d.getBondStatus(BluetoothDevice.TRANSPORT_BREDR) }}" +
                        ", encryption ${ask { d.getEncryptionStatus(BluetoothDevice.TRANSPORT_BREDR) }}",
                )
            }
        }
    }

    /** What the earbuds themselves remember, and whether that changed since the last look. */
    @Synchronized
    fun earbuds(context: Context, memory: PairingMemory) {
        val logs = context.rail.logs
        memory.lines().forEach { logs.pairing("  $it") }
        val p = prefs(context)
        for (bud in listOfNotNull(memory.connected, memory.other)) {
            val keys = bud.keys ?: continue
            if (bud.ident == "?") continue
            val now = keys.sorted().joinToString(",")
            val before = p.getString("keys-${bud.ident}", null)
            if (before != null && before != now) logs.pairing("  EARBUD ${bud.ident}'S PAIRING KEYS CHANGED: [$before] -> [$now]")
            p.edit().putString("keys-${bud.ident}", now).apply()
        }
    }

    /** The events Android only delivers to a running app. Costs nothing while RailANC isn't running. */
    fun listen(context: Context) {
        val filter = IntentFilter().apply {
            addAction(BluetoothAdapter.ACTION_STATE_CHANGED)
            addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED)
            addAction(ENCRYPTION)
            addAction(BluetoothA2dp.ACTION_CONNECTION_STATE_CHANGED)
            addAction(BluetoothHeadset.ACTION_CONNECTION_STATE_CHANGED)
        }
        // exported: Android's Bluetooth is an app of its own. Only the system may send these actions.
        context.registerReceiver(PairingReceiver(), filter, Context.RECEIVER_EXPORTED)
    }

    private const val KEY_MISSING = "android.bluetooth.device.action.KEY_MISSING" // Android 16
    private const val ENCRYPTION = "android.bluetooth.device.action.ENCRYPTION_CHANGE" // Android 16
}

/** Only writes to the pairing log: it never answers, blocks or changes a pairing. */
class PairingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = PairingLog.event(context, intent)
}
