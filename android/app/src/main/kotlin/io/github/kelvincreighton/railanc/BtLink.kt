package io.github.kelvincreighton.railanc

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothSocket
import android.content.Context
import android.content.pm.PackageManager
import io.github.kelvincreighton.railanc.core.BtException
import io.github.kelvincreighton.railanc.core.Link
import io.github.kelvincreighton.railanc.core.LinkLostException
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException
import java.util.UUID
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

/**
 * The earbuds' control channel on the phone: Bluetooth Classic serial (RFCOMM), found by its service UUID
 * (Android does the SDP lookup that linux/railanc/transport.py does by hand). Only one app can hold it:
 * while the Skullcandy app is connected, opening fails.
 */
@SuppressLint("MissingPermission") // every caller checks Bt.hasPermission first
class BtLink private constructor(private val socket: BluetoothSocket) : Link {
    private val incoming = LinkedBlockingQueue<ByteArray>()
    @Volatile private var closed = false

    private val reader = Thread({
        val buf = ByteArray(4096)
        try {
            val input = socket.inputStream
            while (!closed) {
                val n = input.read(buf)
                if (n < 0) break
                if (n > 0) incoming.put(buf.copyOf(n))
            }
        } catch (_: IOException) {
        }
        incoming.put(CLOSED)
    }, "railanc-reader").apply { isDaemon = true }

    override fun write(data: ByteArray) {
        try {
            socket.outputStream.write(data)
            socket.outputStream.flush()
        } catch (e: IOException) {
            throw LinkLostException("connection to the earbuds dropped: ${e.message}")
        }
    }

    override fun read(timeoutMs: Long): ByteArray? {
        val got = incoming.poll(timeoutMs, TimeUnit.MILLISECONDS) ?: return null
        if (got === CLOSED) {
            incoming.put(CLOSED) // stay closed for later reads
            return ByteArray(0)
        }
        return got
    }

    override fun close() {
        closed = true
        try {
            socket.close()
        } catch (_: IOException) {
        }
    }

    companion object {
        private val CLOSED = ByteArray(0)

        /** Skullcandy's own RACE service (RFCOMM 18 on the real earbuds), as the official app uses. */
        val SKULLCANDY: UUID = UUID.fromString("FFEEDDCC-BBAA-9988-7766-554433221100")

        /** Airoha's generic RACE service (RFCOMM 3), the fallback. */
        val AIROHA: UUID = UUID.fromString("00000000-0000-0000-0099-AABBCCDDEEFF")

        /**
         * Opens the channel. Tries Skullcandy's service (secure, then insecure), then Airoha's, and repeats once
         * after a pause, because the earbuds can refuse a channel they have not let go of yet (seen on Linux).
         */
        fun open(device: BluetoothDevice, note: (String) -> Unit): BtLink {
            var last: Exception? = null
            for (round in 1..2) {
                for ((uuid, secure) in listOf(SKULLCANDY to true, SKULLCANDY to false, AIROHA to true)) {
                    val name = (if (uuid == SKULLCANDY) "Skullcandy" else "Airoha") + if (secure) "" else " (insecure)"
                    try {
                        val s = if (secure) device.createRfcommSocketToServiceRecord(uuid)
                        else device.createInsecureRfcommSocketToServiceRecord(uuid)
                        try {
                            s.connect()
                        } catch (e: IOException) {
                            try {
                                s.close()
                            } catch (_: IOException) {
                            }
                            throw e
                        }
                        note("opened the $name control channel")
                        return BtLink(s).also { it.reader.start() }
                    } catch (e: Exception) {
                        last = e
                        note("could not open the $name channel: ${e.message}")
                    }
                }
                if (round == 1) Thread.sleep(1500)
            }
            throw BtException(
                "could not open the earbuds' control channel (${last?.message}). " +
                    "If the Skullcandy app is open, close it and try again.",
            )
        }
    }
}

/** Small Bluetooth helpers. */
@SuppressLint("MissingPermission")
object Bt {
    fun hasPermission(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED

    fun adapter(context: Context): BluetoothAdapter? = context.getSystemService(BluetoothManager::class.java)?.adapter

    fun isOn(context: Context): Boolean = adapter(context)?.isEnabled == true

    /** Paired devices, Rail ANC first. */
    fun paired(context: Context): List<BluetoothDevice> {
        if (!hasPermission(context)) return emptyList()
        val all = adapter(context)?.bondedDevices.orEmpty().toList()
        return all.sortedBy { if (isRail(it)) 0 else 1 }
    }

    fun isRail(d: BluetoothDevice): Boolean = (d.name ?: "").contains("Rail", ignoreCase = true)

    fun device(context: Context, address: String): BluetoothDevice? =
        if (hasPermission(context)) adapter(context)?.getRemoteDevice(address) else null

    /** Whether the earbuds are connected for audio (A2DP or headset), asked through Android's profile proxies. */
    suspend fun isConnected(context: Context, device: BluetoothDevice): Boolean {
        if (!hasPermission(context) || !isOn(context)) return false
        for (profile in listOf(BluetoothProfile.A2DP, BluetoothProfile.HEADSET)) {
            val state = withTimeoutOrNull(2000) {
                suspendCancellableCoroutine { cont ->
                    val adapter = adapter(context) ?: return@suspendCancellableCoroutine cont.resume(null)
                    val ok = adapter.getProfileProxy(context, object : BluetoothProfile.ServiceListener {
                        override fun onServiceConnected(p: Int, proxy: BluetoothProfile) {
                            val s = try {
                                proxy.getConnectionState(device)
                            } catch (_: SecurityException) {
                                null
                            }
                            adapter.closeProfileProxy(p, proxy)
                            if (cont.isActive) cont.resume(s)
                        }

                        override fun onServiceDisconnected(p: Int) {}
                    }, profile)
                    if (!ok && cont.isActive) cont.resume(null)
                }
            }
            if (state == BluetoothProfile.STATE_CONNECTED) return true
        }
        return false
    }
}
