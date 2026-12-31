package io.github.kelvincreighton.railanc

import android.bluetooth.BluetoothDevice
import android.content.Context
import io.github.kelvincreighton.railanc.core.BtException
import io.github.kelvincreighton.railanc.core.CustomEq
import io.github.kelvincreighton.railanc.core.EqBackup
import io.github.kelvincreighton.railanc.core.EqInfo
import io.github.kelvincreighton.railanc.core.Packet
import io.github.kelvincreighton.railanc.core.Pairing
import io.github.kelvincreighton.railanc.core.Profile
import io.github.kelvincreighton.railanc.core.Race
import io.github.kelvincreighton.railanc.core.RailAnc
import io.github.kelvincreighton.railanc.core.RailException
import io.github.kelvincreighton.railanc.core.Session
import io.github.kelvincreighton.railanc.core.applyProfile
import io.github.kelvincreighton.railanc.core.hex
import io.github.kelvincreighton.railanc.core.le32
import io.github.kelvincreighton.railanc.core.onlyOneEarbud
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

enum class Conn { UNKNOWN, NO_PERMISSION, BLUETOOTH_OFF, NOT_CHOSEN, DISCONNECTED, CONNECTED, BUSY }

data class EarbudsState(
    val conn: Conn = Conn.UNKNOWN,
    val name: String? = null,
    val battery: Map<String, Int> = emptyMap(),
    val eq: EqInfo? = null,
    val ancMode: String? = null,
    /** What is being done right now ("Applying your settings…"), or null. */
    val working: String? = null,
    /** The last problem, in plain words, or null. */
    val problem: String? = null,
)

/**
 * Every conversation with the earbuds goes through here, one at a time: the screen, the auto-apply service and
 * the tile share it. Each conversation opens the control channel, does its work and closes it again, so nothing
 * stays connected (and nothing runs) in between.
 */
class Earbuds(private val context: Context, private val store: Store, private val logs: Logs, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(EarbudsState())
    val state: StateFlow<EarbudsState> = _state
    private val mutex = Mutex()

    /** True while the screen is open: then status is refreshed after connects and applies. */
    @Volatile var screenVisible = false

    @Volatile private var lastAutoApply = 0L

    /** Whether to ask the earbuds what they remember of their pairings: once per connection. */
    @Volatile private var askMemory = true

    private fun noteMemory(rail: RailAnc) {
        if (!askMemory) return
        try {
            val m = Pairing.readMemory(rail, PairingLog.salt(context))
            askMemory = false
            PairingLog.earbuds(context, m)
        } catch (e: Exception) { // extra information only: it must never fail what the person asked for
            logs.pairing("  could not read the earbuds' pairing memory: ${e.javaClass.simpleName}: ${e.message}")
        }
    }

    fun device(): BluetoothDevice? = store.address?.let { Bt.device(context, it) }

    /** Picks the paired Rail ANC if none is chosen yet. */
    fun chooseDefault() {
        if (store.address == null) Bt.paired(context).firstOrNull { Bt.isRail(it) }?.let { store.address = it.address }
    }

    fun choose(device: BluetoothDevice) {
        store.address = device.address
        _state.value = EarbudsState()
        scope.launch { refresh() }
    }

    @Suppress("MissingPermission")
    private fun basics(): Pair<Conn?, BluetoothDevice?> {
        if (!Bt.hasPermission(context)) return Conn.NO_PERMISSION to null
        if (!Bt.isOn(context)) return Conn.BLUETOOTH_OFF to null
        chooseDefault()
        val d = device() ?: return Conn.NOT_CHOSEN to null
        _state.update { it.copy(name = d.name ?: "Earbuds") }
        return null to d
    }

    private suspend fun <T> withRail(label: String, working: String, block: (RailAnc) -> T): T = mutex.withLock {
        withContext(Dispatchers.IO) {
            val d = device() ?: throw RailException("no earbuds chosen")
            _state.update { it.copy(working = working) }
            logs.begin(label)
            try {
                val link = BtLink.open(d) { logs.line("         $it") }
                val session = Session(link, log = logs::line)
                try {
                    block(RailAnc(session))
                } finally {
                    session.close()
                }
            } finally {
                logs.end()
                _state.update { it.copy(working = null) }
            }
        }
    }

    /** Turns a failure into the connection state and a plain-words problem. */
    private suspend fun failed(e: Exception, d: BluetoothDevice) {
        val connected = Bt.isConnected(context, d)
        val conn = if (e is BtException && connected) Conn.BUSY else if (connected) Conn.CONNECTED else Conn.DISCONNECTED
        val text = when {
            !connected -> "The earbuds aren't connected."
            e is BtException -> "The earbuds' control channel is busy. If the Skullcandy app is open, close it, then tap Retry."
            else -> e.message ?: e.javaClass.simpleName
        }
        logs.note("problem: ${e.javaClass.simpleName}: ${e.message}")
        _state.update { it.copy(conn = conn, problem = text) }
    }

    /** Reads battery, EQ and noise mode (not the buttons: the earbuds can't report them). */
    suspend fun refresh() {
        val (conn, d) = basics()
        if (conn != null || d == null) {
            _state.update { it.copy(conn = conn ?: Conn.UNKNOWN) }
            return
        }
        if (!Bt.isConnected(context, d)) {
            _state.update { it.copy(conn = Conn.DISCONNECTED, battery = emptyMap(), problem = null) }
            return
        }
        try {
            val st = withRail("status", "Reading the earbuds…") { rail -> rail.status(withButtons = false).also { noteMemory(rail) } }
            _state.update { it.copy(conn = Conn.CONNECTED, battery = st.battery, eq = st.eq, ancMode = st.ancMode, problem = null) }
        } catch (e: Exception) {
            if (e is RailException || e is BtException) failed(e, d) else throw e
        }
    }

    private fun saveBackup(b: EqBackup): String {
        val dir = File(context.filesDir, "backups").apply { mkdirs() }
        val f = File(dir, "eq-backup-${SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date())}.json")
        f.writeText(b.toJson())
        dir.listFiles()?.sortedBy { it.name }?.dropLast(20)?.forEach { it.delete() }
        return f.name
    }

    /** Sends [prof] (all of it, or the part a screen change touched). Returns the result, also saved for the screen/tile. */
    private suspend fun send(prof: Profile, trigger: String, label: String, working: String, force: Boolean = false): LastResult {
        val (conn, d) = basics()
        if (conn != null || d == null) {
            val r = LastResult(System.currentTimeMillis(), false, "Not sent: ${describe(conn)}", trigger)
            _state.update { it.copy(conn = conn ?: Conn.UNKNOWN) }
            return r
        }
        val lines = ArrayList<String>()
        var alone = false
        return try {
            val ok = withRail(label, working) { rail ->
                try {
                    applyProfile(rail, prof, backup = ::saveBackup, force = force) { lines.add(it); logs.line("         $it") }.also { noteMemory(rail) }
                } finally {
                    alone = rail.alone
                }
            }
            val problem = if (ok) null else lines.lastOrNull { "failed" in it }
            _state.update { it.copy(conn = Conn.CONNECTED, problem = problem) }
            LastResult(System.currentTimeMillis(), ok, if (ok) "Settings applied" else problem ?: "Some settings were refused", trigger, !ok && onlyOneEarbud(alone, lines))
        } catch (e: Exception) {
            if (e !is RailException && e !is BtException) throw e
            failed(e, d)
            LastResult(System.currentTimeMillis(), false, _state.value.problem ?: "Couldn't apply", trigger, e is RailException && onlyOneEarbud(alone, lines))
        }
    }

    private fun describe(conn: Conn?): String = when (conn) {
        Conn.NO_PERMISSION -> "RailANC needs the Nearby devices permission"
        Conn.BLUETOOTH_OFF -> "Bluetooth is off"
        Conn.NOT_CHOSEN -> "no earbuds chosen"
        else -> "the earbuds aren't connected"
    }

    /** Applies the whole profile. [trigger]: connect, tile, button, force, retry. [force] rewrites the EQ even if it looks right. */
    suspend fun apply(trigger: String, force: Boolean = false): LastResult {
        val prof = store.profile.value
            ?: return LastResult(System.currentTimeMillis(), false, "Pick your settings in RailANC first", trigger).also { store.setLast(it) }
        val r = send(prof, trigger, "apply-$trigger", "Applying your settings…", force)
        store.setLast(r)
        if (r.ok && screenVisible) refresh()
        return r
    }

    /** Auto-apply after a connect: waits for the audio link to settle, then up to 3 tries, 5 s apart. */
    suspend fun applyAfterConnect(trigger: String): LastResult {
        val now = System.currentTimeMillis()
        if (trigger == "connect") {
            if (now - lastAutoApply < 20_000) {
                logs.note("connect signal repeated within 20 s; already applying")
                return store.last.value ?: LastResult(now, true, "Already applied", trigger)
            }
            lastAutoApply = now
            delay(5000)
        }
        var r: LastResult? = null
        for (attempt in 1..3) {
            val d = device()
            if (d != null && !Bt.isConnected(context, d)) {
                logs.note("earbuds disconnected again; not applying")
                return r ?: LastResult(System.currentTimeMillis(), false, "The earbuds disconnected", trigger)
            }
            r = apply(trigger)
            if (r.ok) return r
            logs.note("apply attempt $attempt failed: ${r.text}" + if (r.oneEarbud) " (one earbud in use: no notification)" else "")
            if (attempt < 3) delay(5000)
        }
        return r!!
    }

    // ---- changes made on the screen: saved to the profile, and sent right away when the earbuds are connected

    fun changeProfile(p: Profile, part: Profile) {
        store.saveProfile(p)
        if (_state.value.conn != Conn.CONNECTED) return
        scope.launch {
            val r = send(part, "screen", "change", "Sending…")
            if (r.ok) refresh() else _state.update { it.copy(problem = r.text) }
        }
    }

    fun setNoise(mode: String) {
        scope.launch {
            val d = device() ?: return@launch
            try {
                withRail("noise-$mode", "Switching noise mode…") { it.setNoise(mode) }
                _state.update { it.copy(ancMode = mode, problem = null) }
            } catch (e: Exception) {
                if (e is RailException || e is BtException) failed(e, d) else throw e
            }
        }
    }

    fun onConnected() {
        askMemory = true
        _state.update { it.copy(conn = Conn.CONNECTED, problem = null) }
        if (screenVisible && !store.autoApply.value) scope.launch { delay(4000); refresh() }
    }

    fun onDisconnected() {
        _state.update { it.copy(conn = Conn.DISCONNECTED, battery = emptyMap()) }
    }

    /**
     * Checks once per app version that this phone computes the custom-EQ filters exactly like the Linux version
     * (the maths uses the phone's own sin/cos/log). The expected bytes ship in the app (spec/vectors/frames.json).
     */
    fun selfCheck(versionCode: Long) {
        val prefs = context.getSharedPreferences("railanc", Context.MODE_PRIVATE)
        if (prefs.getLong("self_check_version", -1) == versionCode) return
        scope.launch(Dispatchers.Default) {
            val result = try {
                val curves = JSONObject(context.assets.open("vectors/frames.json").bufferedReader().use { it.readText() })
                    .getJSONArray("custom_eq")
                var same = 0
                for (i in 0 until curves.length()) {
                    val c = curves.getJSONObject(i)
                    val g = c.getJSONArray("gains")
                    val curve = CustomEq((0 until g.length()).map { g.getDouble(it) }, c.getDouble("master"))
                    val sync = Packet(Race.PEQ_SYNC_UI, curve.uiData() + le32(curve.peak100())).bytes().hex()
                    if (curve.realtime().hex() == c.getString("realtime") && sync == c.getString("sync_ui_frame")) same++
                }
                "EQ maths self-check: $same of ${curves.length()} curves identical to the Linux version"
            } catch (e: Exception) {
                "EQ maths self-check could not run: ${e.message}"
            }
            logs.note(result)
            prefs.edit().putLong("self_check_version", versionCode).putString("self_check", result).apply()
        }
    }

    fun selfCheckResult(): String? =
        context.getSharedPreferences("railanc", Context.MODE_PRIVATE).getString("self_check", null)
}
