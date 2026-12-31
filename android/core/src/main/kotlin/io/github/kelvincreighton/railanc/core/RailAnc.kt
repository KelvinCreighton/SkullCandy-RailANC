// What the Skullcandy app does with the Rail ANC, as RACE conversations. Mirrors linux/railanc/device.py
// step by step; spec/vectors/conversations checks that both send the same frames.
package io.github.kelvincreighton.railanc.core

import java.math.BigDecimal
import java.math.MathContext
import java.math.RoundingMode
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.roundToInt

/** [status]: what the earbuds answered when they refused something, if they did. */
class RailException(message: String, val status: Int? = null) : Exception(message)

/** Rail ANC facts, from the Skullcandy app (see docs/PROTOCOL.md). */
object Rail {
    val EQ_PRESETS: Map<String, Int> = linkedMapOf("music" to 1, "bass" to 2, "podcast" to 3)
    val EQ_PRESET_NAMES: Map<Int, String> = mapOf(1 to "music", 2 to "bass", 3 to "podcast")
    const val EQ_CUSTOM_CATEGORY = 101
    val EQ_BANDS_HZ: List<Int> = listOf(60, 250, 1000, 4000, 12000)
    const val EQ_Q = 0.91
    const val EQ_RANGE_DB = 12

    val ANC_RANGE = -20.0 to 0.0
    val AWARE_RANGE = -90.0 to 6.0
    const val ANC_FILTER = 3
    const val ANC_TYPE = 0
    const val AWARE_FILTER = 4
    const val AWARE_TYPE = 4

    /** The out-of-the-box touch controls (Rail ANC quick start guide). */
    val BUTTON_DEFAULTS: Map<String, String> =
        linkedMapOf("single" to "play_pause", "double" to "track_forward", "triple" to "stay_aware", "hold" to "spotify")
    val BUTTON_SIDES: Map<String, Int> = linkedMapOf("left" to 1, "right" to 2)
    val BUTTON_GESTURES: Map<String, Int> = linkedMapOf("single" to 0x00, "double" to 0x05, "triple" to 0x06, "hold" to 0x02)
    val BUTTON_ACTIONS: Map<String, Int> = linkedMapOf(
        "play_pause" to 0x60, "stay_aware" to 0x94, "track_forward" to 0x5A, "track_back" to 0x5B,
        "volume_up" to 0x0A, "volume_down" to 0x0B, "spotify" to 0xBE, "take_photo" to 0xC0,
        "voice_assistant" to 0x33, "none" to 0x00,
    )

    fun chipFamily(name: String): String {
        val n = name.uppercase()
        return when {
            "AB1562" in n || "AB1563" in n -> "AB1562"
            "AB1565_DUAL_CHIP" in n || "AB1568_DUAL_CHIP" in n -> "AB1568"
            n.startsWith("AB158") || n.startsWith("AB157") || n.startsWith("MT283") -> "AB158X"
            "AB1565" in n || "AB1568" in n || n.startsWith("MT") -> "AB1568"
            else -> "AB155X"
        }
    }

    /** The key-map write for one earbud: side, then single, double, triple, hold, 8 bytes each (the app's bytes). */
    fun buttonsFrame(side: String, full: Map<String, String>): Packet {
        val out = ArrayList<Byte>()
        out.add(BUTTON_SIDES.getValue(side).toByte())
        for ((g, typ) in BUTTON_GESTURES) {
            val ev = BUTTON_ACTIONS.getValue(full.getValue(g))
            for (b in bytesOf(typ, 0, ev and 0xFF, ev shr 8, if (typ == 0x05) 0x0E else 0x08, 0, 0, 0)) out.add(b)
        }
        return Packet(Race.BUTTONS_SET, out.toByteArray())
    }

    fun buttonNames(entries: List<Triple<Int, Int, Int>>): Map<String, String> {
        val g = BUTTON_GESTURES.entries.associate { it.value to it.key }
        val a = BUTTON_ACTIONS.entries.associate { it.value to it.key }
        return entries.associate { (t, _, ev) -> (g[t] ?: "0x%x".format(t)) to (a[ev] ?: "0x%04X".format(ev)) }
    }

    private fun range(mode: String) = if (mode == "anc") ANC_RANGE else AWARE_RANGE

    fun levelToDb(level: Double, mode: String): Double {
        val (lo, hi) = range(mode).let { 10.0.pow(it.first / 10.0) to 10.0.pow(it.second / 10.0) }
        val s = (level / 100.0).coerceIn(0.0, 1.0)
        return 10.0 * log10(s * (hi - lo) + lo)
    }

    fun dbToLevel(db: Double, mode: String): Double {
        val (lo, hi) = range(mode).let { 10.0.pow(it.first / 10.0) to 10.0.pow(it.second / 10.0) }
        return ((10.0.pow(db / 10.0) - lo) / (hi - lo)).coerceIn(0.0, 1.0) * 100.0
    }
}

// ------------------------------------------------------------------ Java float helpers (as in device.py)

internal fun f32(x: Double): Float = x.toFloat()

/** Float.toString(x).toDouble() as Java 19+ does it: the shortest decimal that names the float (platform-independent). */
internal fun f32StrDouble(x: Float): Double {
    if (x.isNaN() || x.isInfinite()) return x.toDouble()
    val exact = BigDecimal(x.toDouble())
    for (p in 1..9) {
        val s = exact.round(MathContext(p, RoundingMode.HALF_EVEN)).toDouble()
        if (s.toFloat() == x) return s
    }
    return x.toDouble()
}

internal fun javaRoundF(v: Float): Int = if (v.isNaN()) 0 else floor((v + 0.5f).toDouble()).toInt()

// ------------------------------------------------------------------ custom EQ payloads

/** The custom curve as the app builds it: 5 peak bands at Q 0.91, written at 44.1 and 48 kHz. */
class CustomEq(val gains: List<Double>, val masterDb: Double = 0.0, var chip: String = "AB1562") {
    private class Ui(val enabled: Boolean, val hz: Float, val gain: Float, val bw: Float, val q: Float)

    private val ui: List<Ui>
    private val masterF: Float

    init {
        if (gains.size != Rail.EQ_BANDS_HZ.size) throw RailException("custom EQ needs ${Rail.EQ_BANDS_HZ.size} gains")
        for (g in gains) {
            if (g < -Rail.EQ_RANGE_DB || g > Rail.EQ_RANGE_DB) throw RailException("gain $g is outside -12..+12 dB")
        }
        val q = f32(Rail.EQ_Q)
        ui = (0 until 10).map { i ->
            if (i < gains.size) {
                val hz = f32(Rail.EQ_BANDS_HZ[i].toDouble())
                val bw = f32(hz.toDouble() / q.toDouble())
                Ui(true, hz, f32(gains[i]), bw, f32(hz.toDouble() / bw.toDouble()))
            } else {
                Ui(false, 0f, 0f, 0f, Float.NaN)
            }
        }
        masterF = f32(masterDb)
    }

    fun bands(): List<AirohaPeqBand> =
        ui.filter { it.enabled }.map { AirohaPeqBand(f32StrDouble(it.hz), f32StrDouble(it.gain), f32StrDouble(it.q)) }

    private fun rates(): List<Pair<Int, Double>> {
        val all = listOf(1 to 44100.0, 2 to 48000.0, 5 to 88200.0, 6 to 96000.0)
        return if (chip == "AB158X") all else all.take(2)
    }

    fun coefBlocks(): List<ByteArray> = rates().map { (rid, fs) ->
        val r = AirohaPeq.coefficients(fs, bands(), masterF.toDouble(), AirohaPeq.Library.SERIALIZE)
        val shorts = r.shorts ?: throw RailException("the EQ library refuses this curve (code ${r.code})")
        var b = le16(rid) + le16(shorts.size)
        for (s in shorts) b += le16(s.toInt())
        b
    }

    fun realtime(): ByteArray {
        val blocks = coefBlocks()
        var out = le16(blocks.size) + bytesOf(0, 0)
        for (b in blocks) out += b
        return out
    }

    fun uiData(): ByteArray {
        // rescale flag 0 and value 0, as the Skullcandy app stored them (hardware, 2026-12-12)
        var out = bytesOf(0, 0, 0, 0, 0)
        for (u in ui) {
            out += bytesOf(if (u.enabled) 1 else 0, 2)
            for (v in listOf(u.hz, u.gain, u.bw, u.q)) {
                out += le32(if (v.isNaN()) 0 else javaRoundF(f32(v.toDouble() * f32(100.0).toDouble())))
            }
        }
        return out
    }

    // the app stored 44100 in the rate field (hardware, 2026-12-12)
    fun uiExt(): ByteArray = le32(Rail.EQ_CUSTOM_CATEGORY) + le32(0) + le32(44100) + le16(gains.size) +
        le32((masterF.toDouble() * 100.0).toInt())

    fun peak100(): Int = (AirohaPeq.peakDb(bands(), masterF.toDouble(), AirohaPeq.Library.SERIALIZE) * 100.0).toInt()
}

// ------------------------------------------------------------------ PEQ subset bookkeeping

data class PeqRecord(val coefKey: Int, val custom: Boolean, val offset: Int, val category: Int)

class PeqPath(val audioPath: ByteArray, val subsetKey: Int, val subset: ByteArray, val records: List<PeqRecord>)

internal fun parseRecords(subset: ByteArray, coefBase: Int): List<PeqRecord> {
    if (subset.size < 2) return emptyList()
    val count = u16(subset, 0)
    var at = 2
    val out = ArrayList<PeqRecord>()
    repeat(count) {
        if (at + 5 >= subset.size) return out
        val n = u16(subset, at)
        val key = u16(subset, at + 4)
        val c = key - coefBase - Race.PEQ_CUSTOM_OFFSET
        if (c in 0..3) out.add(PeqRecord(key, true, c, c + Rail.EQ_CUSTOM_CATEGORY))
        else out.add(PeqRecord(key, false, 0, out.size + 1))
        at += n * 4 + 2
    }
    return out
}

internal fun updatedSubset(subset: ByteArray, coefKey: Int): ByteArray {
    if (le16(coefKey).hex().replace(" ", "") in subset.hex().replace(" ", "")) return subset
    val n = u16(subset, 0) + 1
    return le16(n) + subset.copyOfRange(2, subset.size) + bytesOf(1, 0, 0, 0) + le16(coefKey)
}

// ------------------------------------------------------------------ the earbuds

data class EqInfo(val group: Int, val groups: Int, val mode: String, val gains: List<Double>? = null)

data class Status(
    val chip: String,
    val family: String,
    val battery: Map<String, Int>,
    val ancMode: String?,
    val ancRaw: Int?,
    val levelDb: Double?,
    val level: Int?,
    val eq: EqInfo,
)

/** An EQ memory backup, in the same JSON format as the Linux version ('railanc restore' can read it). */
class EqBackup(val chip: String, val time: String, val group: Int, val connected: Map<Int, ByteArray>, val other: Map<Int, ByteArray>) {
    fun toJson(): String {
        fun side(m: Map<Int, ByteArray>) = m.entries.joinToString(",\n  ", "{\n  ", "\n }") { (k, v) ->
            "\"%04X\": \"%s\"".format(k, v.hex().replace(" ", "").lowercase())
        }
        return "{\n \"chip\": \"$chip\",\n \"time\": \"$time\",\n \"group\": $group,\n" +
            " \"connected\": ${side(connected)},\n \"other\": ${if (other.isEmpty()) "{}" else side(other)}\n}"
    }
}

/** What an earbud answers when asked to set the buttons of the side that isn't in use. */
const val STATUS_ABSENT = 0xFE

/** The custom curve (EF00) of an earbud that has gone back to factory settings; see FACTORY_EQ_UI in linux/railanc/device.py. */
val FACTORY_EQ_UI: ByteArray = (
        "000000000001027017000000000000C11900005B0000000102A861000000000000516B00005B0000000102A0860100000000" +
        "0042AD01005B0000000102801A06000000000008B506005B0000000102804F120000000000191F14005B0000000002A08601" +
        "000000000050C30000C80000000002400D030000000000A0860100C80000000002801A060000000000400D0300C800000000" +
        "0200350C0000000000801A0600C80000000002006A18000000000000350C00C8000000"
    ).chunked(2).map { it.toInt(16).toByte() }.toByteArray()

class RailAnc(val s: Session) {
    var chipName: String? = null
        private set
    var family: String? = null
        private set
    private var nvdmVersion: Int? = null
    private var partner: ByteArray? = null
    private var partnerChecked = false

    /** True once the connected earbud has said that no other earbud is there. Asks nothing itself. */
    var alone = false
        private set

    /** Was the connected / the other earbud on factory settings when [holdsCustom] last looked? */
    var connectedFactory = false
        private set
    var otherFactory = false
        private set
    var awareFilter = Rail.AWARE_FILTER
    var awareType = Rail.AWARE_TYPE

    private fun ok(p: Packet?, what: String): Packet {
        if (p == null) throw RailException("no answer from the earbuds to $what")
        if (p.status != 0 && p.status != -1) throw RailException("the earbuds refused $what (status ${p.status})", p.status)
        return p
    }

    fun nvRead(key: Int, length: Int = Race.PEQ_READ_LENGTH, relayed: Boolean = false): ByteArray {
        val q = Race.nvRead(key, length)
        val p = if (relayed) s.requestRelayed(needPartner(), q) else s.request(q)
        return (p ?: throw RailException("no answer reading NV key %04X".format(key))).data
    }

    fun readChip(): String {
        chipName?.let { return it }
        val text = String(nvRead(Race.NV_CHIP_NAME), Charsets.US_ASCII).trimEnd('\u0000').trim()
        if (text.length < 4) throw RailException("unexpected chip name answer '$text'")
        chipName = text
        family = Rail.chipFamily(text)
        if (family == "AB1568") nvdmVersion = nvRead(Race.NV_NVDM_VERSION).firstOrNull()?.toInt()?.and(0xFF) ?: 0
        return text
    }

    private val v3: Boolean get() = family == "AB158X" || (family == "AB1568" && (nvdmVersion ?: 0) > 1)

    /** (audio path key, group base, coefficient base) for this chip. */
    val keys: Triple<Int, Int, Int>
        get() = if (v3) Triple(Race.PEQ_AUDIO_PATH_V3, Race.PEQ_GROUP_BASE_V3, Race.PEQ_COEF_BASE_V3)
        else Triple(Race.PEQ_AUDIO_PATH, Race.PEQ_GROUP_BASE, Race.PEQ_COEF_BASE)

    fun readPartner(): ByteArray? {
        if (!partnerChecked) {
            partnerChecked = true
            val p = s.request(Packet(Race.RELAY_DST))
            if (p != null) {
                partner = partnerIn(p)
                alone = partner == null
            }
        }
        return partner
    }

    private fun partnerIn(p: Packet): ByteArray? {
        val d = p.payload
        return (0 until d.size - 1 step 2).map { d.copyOfRange(it, it + 2) }.firstOrNull { it[0].toInt() == Race.PEQ_PARTNER_DST }
    }

    /** Listen until the connected earbud announces that the other one has joined it (seen 2026-12-31). */
    fun partnerJoins(ms: Long, stop: () -> Boolean = { false }): Boolean {
        repeat(maxOf(1, (ms / 250).toInt())) {
            if (stop()) return false
            if (s.waitFor(250) { it.type == Race.TYPE_INDICATION && it.id == Race.RELAY_DST && partnerIn(it) != null } != null) {
                partnerChecked = false // ask again who is there
                alone = false
                return true
            }
        }
        return false
    }

    private fun needPartner(): ByteArray = readPartner()
        ?: throw RailException("could not reach the second earbud: take both earbuds out of the case and try again")

    // ---- status

    /** Levels in %: connected_bud, other_bud, case (when it reports). The level comes as an indication. */
    fun battery(): Map<String, Int> {
        val out = LinkedHashMap<String, Int>()
        val (rsp, ind) = s.requestIndication(Packet.of(Race.BATTERY, 0))
        for (p in listOf(ind, rsp)) {
            if (p != null && p.status == 0 && p.data.size >= 2 && (p.data[1].toInt() and 0xFF) in 0..100) {
                out["connected_bud"] = p.data[1].toInt() and 0xFF
                break
            }
        }
        val dst = readPartner()
        if (dst != null) {
            val q = s.requestRelayed(dst, Packet.of(Race.BATTERY, 0), indication = true)
            if (q != null && q.status == 0 && q.data.size >= 2 && (q.data[1].toInt() and 0xFF) in 0..100) {
                out["other_bud"] = q.data[1].toInt() and 0xFF
            }
        }
        val c = s.request(Packet(Race.CASE_BATTERY))
        if (c != null && c.status == 0 && c.data.isNotEmpty() && (c.data[0].toInt() and 0xFF) in 1..100) { // FF = not reporting
            out["case"] = c.data[0].toInt() and 0xFF
        }
        return out
    }

    fun ancState(): Pair<String?, Int?> {
        val p = s.request(Race.mmiGet(Race.MMI_ANC))
        if (p == null || p.status != 0 || p.data.isEmpty()) return null to null
        val b = p.data[0].toInt() and 0xFF
        return when (b) {
            in 1..4 -> "anc" to b
            in 9..11 -> "aware" to b
            else -> "off" to b
        }
    }

    /** First gain of the strength read, little endian (the Rail ANC answered D4 FE = -3.00 dB, 2026-12-12). */
    fun ancGainDb(): Double? {
        val p = s.request(Packet.of(Race.ANC, 0, Race.ANC_GAIN_READ)) ?: return null
        val d = p.payload
        if (d.size < 4 || d[0].toInt() != 0 || d[1].toInt() != Race.ANC_GAIN_READ) return null
        return u16(d, 2).toShort() / 100.0
    }

    private fun buttonEntries(raw: ByteArray): List<Triple<Int, Int, Int>> {
        val d = if (raw.size % 8 == 1) raw.copyOfRange(1, raw.size) else raw
        val out = ArrayList<Triple<Int, Int, Int>>()
        var at = 0
        while (at < d.size - 7) {
            val typ = d[at].toInt() and 0xFF
            val key = d[at + 1].toInt() and 0xFF
            val ev = u16(d, at + 2)
            if (key == 0 && typ in Rail.BUTTON_GESTURES.values) out.add(Triple(typ, key, ev))
            at += 8
        }
        return out
    }

    /**
     * One earbud's key map. Before anything wrote it, the Rail ANC answers with status only (2026-12-12); once
     * written, the response itself carries the four entries (phone log, 2026-12-13). A follow-up indication is
     * waited for only when the response has none.
     */
    fun buttons(side: Int): List<Triple<Int, Int, Int>> {
        val q = Packet.of(Race.BUTTONS_GET, side)
        val rsp = s.request(q) ?: return emptyList()
        val e = buttonEntries(rsp.payload)
        if (e.isNotEmpty() || (rsp.status != 0 && rsp.status != -1)) return e
        val ind = s.waitFor(700) { it.type == Race.TYPE_INDICATION && it.id == q.id } ?: return emptyList()
        return buttonEntries(ind.payload)
    }

    fun status(withButtons: Boolean = true): Status {
        val chip = readChip()
        val battery = battery()
        val (mode, raw) = ancState()
        var levelDb: Double? = null
        var level: Int? = null
        if (mode == "anc" || mode == "aware") {
            ancGainDb()?.let {
                levelDb = it
                level = Rail.dbToLevel(it, mode).roundToInt()
            }
        }
        val eq = readEq()
        if (withButtons) for (side in Rail.BUTTON_SIDES.values) buttons(side)
        return Status(chip, family ?: "", battery, mode, raw, levelDb, level, eq)
    }

    // ---- equaliser

    fun readPath(coefKey: Int = 0, relayed: Boolean = false): PeqPath {
        val (audioKey, groupBase, coefBase) = keys
        val path = nvRead(audioKey, relayed = relayed)
        var subsetKey = groupBase
        if (path.size >= 2 && path.any { it.toInt() != 0 }) {
            val count = u16(path, 0)
            for (i in 0 until count) {
                val at = i * 4
                if (at + 5 < path.size && u16(path, at + 2) == 0) {
                    subsetKey = u16(path, at + 4)
                    break
                }
            }
        }
        var subset = nvRead(subsetKey, relayed = relayed)
        if (subset.all { it.toInt() == 0 }) subset = bytesOf(1, 0, 1, 0, 0, 0) + le16(coefKey)
        return PeqPath(path, subsetKey, subset, parseRecords(subset, coefBase))
    }

    fun runningGroup(): Int {
        val p = ok(s.request(Race.mmiGet(Race.MMI_PEQ)), "the EQ read")
        return p.data.firstOrNull()?.toInt()?.and(0xFF) ?: 0
    }

    /** The custom curve's (hz, gain) pairs held in an EF00 record. */
    private fun heldBands(d: ByteArray): List<Pair<Double, Double>> {
        val out = ArrayList<Pair<Double, Double>>()
        var at = 5
        while (at + 18 <= d.size) {
            if (d[at].toInt() == 1) out.add(i32(d, at + 2) / 100.0 to i32(d, at + 6) / 100.0)
            at += 18
        }
        return out
    }

    fun readEq(): EqInfo {
        readChip()
        val path = readPath(0)
        val idx = runningGroup()
        val n = path.records.size
        if (idx !in 1..n) return EqInfo(idx, n, "unknown")
        val rec = path.records[idx - 1]
        if (!rec.custom) return EqInfo(idx, n, Rail.EQ_PRESET_NAMES[rec.category] ?: "preset ${rec.category}")
        val held = heldBands(nvRead(Race.PEQ_UI_DATA + rec.offset))
        val gains = Rail.EQ_BANDS_HZ.map { hz -> held.firstOrNull { kotlin.math.abs(it.first - hz) < 1 }?.second ?: 0.0 }
        return EqInfo(idx, n, "custom", gains)
    }

    fun selectPreset(name: String) {
        val category = Rail.EQ_PRESETS[name] ?: throw RailException("unknown preset $name")
        readChip()
        val path = readPath(0)
        val idx = path.records.indexOfFirst { !it.custom && it.category == category } + 1
        if (idx <= 0) throw RailException("the earbuds do not list preset $name (groups: ${path.records.size})")
        ok(s.request(Race.mmiSetPeqGroup(idx)), "selecting EQ group $idx")
        ok(s.request(Race.mmiGet(Race.MMI_PEQ)), "the EQ read-back")
    }

    /** Re-select the custom group if the earbuds still hold this exact curve; no NV write. True when done. */
    fun selectStoredCustom(gains: List<Double>): Boolean {
        readChip()
        val path = readPath(0)
        val idx = path.records.indexOfFirst { it.custom && it.offset == 0 } + 1
        if (idx <= 0) return false
        val held = heldBands(nvRead(Race.PEQ_UI_DATA))
        val want = Rail.EQ_BANDS_HZ.zip(gains)
        if (held.size != want.size ||
            held.zip(want).any { (h, w) -> kotlin.math.abs(h.first - w.first) > 0.5 || kotlin.math.abs(h.second - w.second) > 0.05 }
        ) return false
        ok(s.request(Race.mmiSetPeqGroup(idx)), "selecting EQ group $idx")
        ok(s.request(Race.mmiGet(Race.MMI_PEQ)), "the EQ read-back")
        return true
    }

    /**
     * Whether one earbud ([relayed]: the other one) has exactly this curve stored: the bands, the filter
     * coefficients it plays with, and the custom entry in its EQ list. Each earbud keeps its own copy, and the
     * copies can differ (one earbud louder than the other, 2026-12-29).
     */
    fun holdsCustom(curve: CustomEq, relayed: Boolean = false): Boolean {
        readChip()
        curve.chip = family ?: "AB1562"
        val coefKey = keys.third + Race.PEQ_CUSTOM_OFFSET
        if (relayed) otherFactory = false else connectedFactory = false
        val path = readPath(0, relayed)
        if (path.records.none { it.custom && it.offset == 0 }) return false
        val n = 5 + 18 * Rail.EQ_BANDS_HZ.size
        val ui = nvRead(Race.PEQ_UI_DATA, relayed = relayed)
        val want = curve.uiData()
        ui.contentEquals(FACTORY_EQ_UI).let { if (relayed) otherFactory = it else connectedFactory = it }
        // on/off and gain of each band (the app rounds the bandwidth field differently, so not every byte)
        if (ui.size < n) return false
        for (at in 5 until n step 18) if (ui[at] != want[at] || i32(ui, at + 6) != i32(want, at + 6)) return false
        return nvRead(coefKey, relayed = relayed).contentEquals(curve.realtime())
    }

    /** [holdsCustom] for the other earbud; null when only one earbud is in use. */
    fun otherHoldsCustom(curve: CustomEq): Boolean? {
        val dst = readPartner() ?: return null
        // its running EQ group, for the log only: not verified on hardware, so nothing depends on the answer
        s.requestRelayed(dst, Race.mmiGet(Race.MMI_PEQ), timeoutMs = 1000)
        return holdsCustom(curve, relayed = true)
    }

    /**
     * Write a curve the connected earbud already has. A neighbouring curve (1 dB nearer flat) goes first, so the
     * earbuds see a change: moving the EQ and moving it back is what cured a mismatch on the real ones.
     */
    fun rewriteCustomEq(curve: CustomEq) {
        writeCustomEq(CustomEq(curve.gains.map { if (it < 0) it + 1 else it - 1 }, curve.masterDb))
        writeCustomEq(curve)
    }

    /**
     * Write to the other earbud (relayed) first, then the connected one, as Airoha's SDK does. With one earbud in use
     * only that one is written; the other is put right when it is back ([otherHoldsCustom]).
     */
    private fun both(packet: Packet, what: String) {
        if (!alone) ok(s.requestRelayed(needPartner(), packet), "$what (other earbud)")
        ok(s.request(packet), what)
    }

    /** Read the NV keys a custom EQ write touches, from both earbuds, so they can be restored. */
    fun backupEq(time: String): EqBackup {
        readChip()
        val (audioKey, _, coefBase) = keys
        val path = readPath(0)
        val coefKey = coefBase + Race.PEQ_CUSTOM_OFFSET
        val keyList = sortedSetOf(audioKey, path.subsetKey, coefKey, Race.PEQ_UI_DATA, Race.PEQ_UI_EXT, Race.PEQ_UI_PEAK).toList()
        val group = runningGroup()
        val connected = linkedMapOf<Int, ByteArray>()
        val other = linkedMapOf<Int, ByteArray>()
        for (k in keyList) connected[k] = nvRead(k)
        if (readPartner() != null) for (k in keyList) other[k] = nvRead(k, relayed = true)
        return EqBackup(chipName ?: "", time, group, connected, other)
    }

    /** The app's custom-curve write (Airoha PEQ, category 101), step by step, stopping at the first refusal. */
    fun writeCustomEq(curve: CustomEq) {
        readChip()
        curve.chip = family ?: "AB1562"
        val coefKey = keys.third + Race.PEQ_CUSTOM_OFFSET // custom slot 0
        val rt = curve.realtime()
        val ui = curve.uiData()
        val peak = curve.peak100()
        if (readPartner() == null && !alone) needPartner() // it didn't say: stop before writing anything

        // 1. sync the curve to the firmware UI (no answer awaited) and apply it live
        s.send(Packet(Race.PEQ_SYNC_UI, ui + le32(peak)))
        ok(s.request(Packet(Race.PEQ_REALTIME, bytesOf(0) + rt)), "the live EQ update")
        // 2. store the curve's UI data, extra data and peak on both earbuds
        both(Race.nvWrite(Race.PEQ_UI_DATA, ui), "storing the EQ bands")
        both(Race.nvWrite(Race.PEQ_UI_EXT, curve.uiExt()), "storing the EQ settings")
        both(Race.nvWrite(Race.PEQ_UI_PEAK, le32(peak) + ByteArray(4)), "storing the EQ peak") // 8 bytes, as the app
        // 3. store the coefficients and add the custom group to the PEQ subset
        var path = readPath(coefKey)
        both(Race.nvWrite(coefKey, rt), "storing the EQ coefficients")
        both(Race.nvWrite(path.subsetKey, updatedSubset(path.subset, coefKey)), "updating the EQ group list")
        both(Packet(Race.PEQ_SAVE_STATUS, bytesOf(0) + le16(coefKey)), "saving the EQ")
        // 4. pick the custom group
        path = readPath(coefKey)
        val found = path.records.indexOfFirst { it.custom && it.offset == 0 } + 1
        val idx = if (found > 0) found else path.records.size + 1
        ok(s.request(Race.mmiSetPeqGroup(idx)), "selecting EQ group $idx")
        ok(s.request(Race.mmiGet(Race.MMI_PEQ)), "the EQ read-back")
    }

    // ---- noise control

    fun setNoise(mode: String) {
        val p = when (mode) {
            "off" -> Packet.of(Race.ANC, 0, Race.ANC_OFF, 1)
            "anc" -> Packet.of(Race.ANC, 0, Race.ANC_ON, Rail.ANC_FILTER, Rail.ANC_TYPE, 1)
            "aware" -> Packet.of(Race.ANC, 0, Race.ANC_ON, awareFilter, awareType, 1)
            else -> throw RailException("noise mode must be anc, aware or off")
        }
        ok(s.request(p), "switching noise mode to $mode")
    }

    // ---- buttons

    /**
     * Write one earbud's whole key map (the app always writes all four gestures). Gestures not in [changes] keep
     * what the earbuds report, or the factory default (the Rail ANC doesn't report its map). Returns the map written.
     * [trustRead]: skip the write when the earbuds report that very map, to spare their memory.
     */
    fun setButtons(side: String, changes: Map<String, String>, trustRead: Boolean = false): Map<String, String> {
        val s0 = Rail.BUTTON_SIDES[side] ?: throw RailException("side must be left or right")
        for ((g, a) in changes) {
            if (g !in Rail.BUTTON_GESTURES || a !in Rail.BUTTON_ACTIONS) throw RailException("unknown gesture or action: $g=$a")
        }
        val now = Rail.buttonNames(buttons(s0))
        val full = linkedMapOf<String, String>()
        for (g in Rail.BUTTON_GESTURES.keys) full[g] = changes[g] ?: now[g] ?: Rail.BUTTON_DEFAULTS.getValue(g)
        if (!(trustRead && full == now)) ok(s.request(Rail.buttonsFrame(side, full)), "setting the $side buttons")
        return full
    }
}
