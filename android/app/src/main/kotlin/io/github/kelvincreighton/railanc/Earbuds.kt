package io.github.kelvincreighton.railanc

import android.bluetooth.BluetoothDevice
import android.content.Context
import io.github.kelvincreighton.railanc.core.ApplyReport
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
import io.github.kelvincreighton.railanc.core.LinkLostException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicInteger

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

    /** Counts connections, so that an apply waiting for one that has ended gives way to the next. */
    @Volatile private var connection = 0

    /** Whether to ask the earbuds what they remember of their pairings: once per connection. */
    @Volatile private var askMemory = true

    private fun noteMemory(rail: RailAnc) {
        if (!askMemory || store.keysRefused) return
        try {
            val m = Pairing.readMemory(rail, PairingLog.salt(context))
            askMemory = false
            PairingLog.earbuds(context, m)
            if (m.connected.keysNote.startsWith("refused")) store.keysRefused = true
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

    /** How many want the control channel now: whoever only listens on it makes way. */
    private val wanted = AtomicInteger()

    private suspend fun <T> withRail(label: String, working: String?, block: (RailAnc) -> T): T {
        wanted.incrementAndGet()
        try {
            mutex.lock()
        } finally {
            wanted.decrementAndGet()
        }
        return try {
            talk(label, working, block)
        } finally {
            mutex.unlock()
        }
    }

    private suspend fun <T> talk(label: String, working: String?, block: (RailAnc) -> T): T {
        return withContext(Dispatchers.IO) {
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
        if (e is BtException) delay(1000) // the channel goes first: Android needs a moment to notice a disconnect
        val connected = Bt.isConnected(context, d)
        val conn = if (e is BtException && e !is LinkLostException && connected) Conn.BUSY else if (connected) Conn.CONNECTED else Conn.DISCONNECTED
        val text = when {
            !connected -> "The earbuds aren't connected."
            e is LinkLostException -> "The connection to the earbuds dropped. Tap Retry."
            e is BtException -> "The earbuds' control channel is busy. If the Skullcandy app is open, close it, then tap Retry."
            else -> e.message ?: e.javaClass.simpleName
        }
        logs.note("problem: ${e.javaClass.simpleName}: ${e.message}")
        _state.update { it.copy(conn = conn, problem = text) }
    }

    /** Reads battery, EQ and noise mode. [heal]: also serve a second earbud that joined after the last apply. */
    suspend fun refresh(heal: Boolean = true) {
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
            if (heal && store.onlyOne && store.autoApply.value && "other_bud" in st.battery) apply("joined")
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
    private suspend fun send(prof: Profile, trigger: String, label: String, working: String, force: Boolean = false, full: Boolean = false): LastResult {
        val (conn, d) = basics()
        if (conn != null || d == null) {
            val r = LastResult(System.currentTimeMillis(), false, "Not sent: ${describe(conn)}", trigger)
            _state.update { it.copy(conn = conn ?: Conn.UNKNOWN) }
            return r
        }
        val lines = ArrayList<String>()
        val report = ApplyReport()
        val buttons = prof.buttonsBySide().toString()
        val known = full && store.buttonsOnBoth == buttons
        if (full || prof.buttonsBySide().isNotEmpty()) store.buttonsOnBoth = null // until this has worked
        return try {
            val ok = withRail(label, working) { rail ->
                applyProfile(rail, prof, ::saveBackup, force, known, report) { lines.add(it); logs.line("         $it") }.also { noteMemory(rail) }
            }
            if (full) {
                if (ok && !report.alone) store.buttonsOnBoth = buttons
                store.onlyOne = report.alone || store.onlyOne && !ok // a failed try doesn't settle it
            } else if (report.alone) {
                store.onlyOne = true
            }
            noteReset(report, ok)
            val problem = if (ok) null else lines.lastOrNull { "failed" in it }
            _state.update { it.copy(conn = Conn.CONNECTED, problem = problem) }
            LastResult(System.currentTimeMillis(), ok, if (ok) success(report) else problem ?: "Some settings were refused", trigger)
        } catch (e: Exception) {
            if (e !is RailException && e !is BtException) throw e
            failed(e, d)
            LastResult(System.currentTimeMillis(), false, _state.value.problem ?: "Couldn't apply", trigger)
        }
    }

    private fun success(r: ApplyReport) = when {
        !r.alone -> "Settings applied"
        r.side != null -> "Applied to the ${r.side} earbud (the ${r.absent} one isn't in use)"
        else -> "Applied to the earbud in use"
    }

    /** An earbud back on factory settings has probably lost its pairings too: for the log and the screen, no alert. */
    private fun noteReset(r: ApplyReport, ok: Boolean) {
        if (r.alone) logs.pairing("  one earbud in use: ${r.side ?: "which one is unknown"}")
        if (r.reset.isEmpty()) return
        for (bud in r.reset) logs.pairing("THE ${bud.uppercase()} EARBUD HAD GONE BACK TO FACTORY SETTINGS (put right: ${if (ok) "yes" else "no"})")
        // earbuds that never had these settings look the same: only call it a reset once an apply has worked
        if (store.last.value != null) {
            store.setReset(if (r.reset.size > 1) "Both earbuds" else r.reset[0].let { if (it == "left" || it == "right") "Your $it earbud" else "One earbud" })
        }
    }

    private fun describe(conn: Conn?): String = when (conn) {
        Conn.NO_PERMISSION -> "RailANC needs the Nearby devices permission"
        Conn.BLUETOOTH_OFF -> "Bluetooth is off"
        Conn.NOT_CHOSEN -> "no earbuds chosen"
        else -> "the earbuds aren't connected"
    }

    /**
     * Whether the second earbud is in use too; null when the earbuds can't be asked now. [listenMs]: if it isn't, keep
     * the channel open that long to hear it join, but let go as soon as something else wants it or this connection ends.
     */
    suspend fun bothInUse(listenMs: Long = 0): Boolean? {
        val mine = connection
        val (conn, d) = basics()
        if (conn != null || d == null || !Bt.isConnected(context, d)) return null
        return try {
            withRail("second-earbud", null) { rail ->
                rail.readPartner() != null || listenMs > 0 && rail.partnerJoins(listenMs) { wanted.get() > 0 || mine != connection }
            }
        } catch (e: Exception) {
            if (e is RailException || e is BtException) null else throw e
        }
    }

    /** After an apply that reached one earbud: the other often follows within seconds, so listen for it a while. */
    suspend fun serveSecondEarbud() {
        val mine = connection
        val until = System.currentTimeMillis() + LISTEN_MS
        while (store.onlyOne && store.autoApply.value && mine == connection) {
            val left = until - System.currentTimeMillis()
            if (left <= 0) return
            if (bothInUse(left) ?: return) return applyJoined(mine)
            delay(1000) // someone else needed the channel
        }
    }

    /** The second earbud is there: give it its settings, once it has settled in. */
    suspend fun applyJoined(mine: Int = connection) {
        logs.note("the second earbud joined; applying")
        logs.pairing("the second earbud joined")
        delay(JOIN_SETTLE_MS)
        if (mine == connection && store.onlyOne) apply("joined")
    }

    /** Applies the whole profile. [trigger]: connect, joined, tile, button, force. [force] rewrites the EQ even if it looks right. */
    suspend fun apply(trigger: String, force: Boolean = false): LastResult {
        val prof = store.profile.value
            ?: return LastResult(System.currentTimeMillis(), false, "Pick your settings in RailANC first", trigger).also { store.setLast(it) }
        val r = send(prof, trigger, "apply-$trigger", "Applying your settings…", force, full = true)
        store.setLast(r)
        if (trigger != "joined") { // the job plans its own next look; cancelling it here would stop it halfway
            if (r.ok && store.onlyOne) SecondEarbudJob.schedule(context, 0) else SecondEarbudJob.cancel(context)
        }
        if (r.ok && screenVisible) refresh(heal = false)
        return r
    }

    /** Auto-apply after a connect: waits for the audio link to settle, then up to 3 tries, 5 s apart. */
    suspend fun applyAfterConnect(trigger: String): LastResult {
        val now = System.currentTimeMillis()
        val mine = connection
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
            if (trigger == "connect" && mine != connection || d != null && !Bt.isConnected(context, d)) {
                logs.note("earbuds disconnected again; not applying")
                return r ?: LastResult(System.currentTimeMillis(), false, "The earbuds disconnected", trigger)
            }
            r = apply(trigger)
            if (r.ok) return r
            logs.note("apply attempt $attempt failed: ${r.text}")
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
        connection++
        lastAutoApply = 0 // the next connect is a new one, however soon it comes
        SecondEarbudJob.cancel(context)
        _state.update { it.copy(conn = Conn.DISCONNECTED, battery = emptyMap(), problem = null) }
    }

    private companion object {
        const val LISTEN_MS = 30_000L
        const val JOIN_SETTLE_MS = 5_000L // an earbud still refused its buttons 2 s after joining (2026-12-31)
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
