// Profiles: the settings a person wants on their earbuds, and how they are put back.
// Mirrors linux/railanc/profile.py: same file format (spec/profiles/*.toml), same checks, same order.
//
// Order of an apply:
//   1. EQ: both earbuds are checked, because each keeps its own copy. Nothing is sent if both hold this
//      curve and it is running; it is re-selected if both hold it; else the EQ memory is backed up, the
//      curve is written to both and checked again. force always writes. A preset is simply selected.
//   2. Noise mode, if the profile names one (strength is never sent: not verified on hardware).
//   3. Buttons: one whole-map write per earbud side named in the profile.
// A failed button write, or an other earbud whose EQ can't be checked, is reported and the rest is still
// tried; an EQ write failure stops the apply.
package io.github.kelvincreighton.railanc.core

import kotlin.math.abs

data class Profile(
    /** custom, music, bass, podcast, or null to leave the EQ alone. */
    val eqMode: String? = null,
    val gains: List<Double> = listOf(0.0, 0.0, 0.0, 0.0, 0.0),
    val master: Double = 0.0,
    /** anc, aware, off, or null to leave it alone. */
    val noiseMode: String? = null,
    /** "left_single" -> "volume_down", ... */
    val buttons: Map<String, String> = emptyMap(),
) {
    /** Problems with the profile, in plain words; empty when it is fine. */
    fun check(): List<String> {
        val problems = ArrayList<String>()
        if (eqMode != null && eqMode != "custom" && eqMode !in Rail.EQ_PRESETS) {
            problems.add("eq.mode must be custom, ${Rail.EQ_PRESETS.keys.joinToString(", ")} (not '$eqMode')")
        }
        if (eqMode == "custom") {
            try {
                CustomEq(gains, master)
            } catch (e: RailException) {
                problems.add("eq.gains: ${e.message}")
            }
        }
        if (noiseMode != null && noiseMode !in setOf("anc", "aware", "off")) {
            problems.add("noise.mode must be anc, aware or off (not '$noiseMode')")
        }
        for ((key, action) in buttons) {
            val side = key.substringBefore("_")
            val gesture = key.substringAfter("_", "")
            if (side !in Rail.BUTTON_SIDES || gesture !in Rail.BUTTON_GESTURES) {
                problems.add("buttons.$key: use left_/right_ + single, double, triple or hold")
            } else if (action !in Rail.BUTTON_ACTIONS) {
                problems.add("buttons.$key: unknown action '$action'")
            }
        }
        return problems
    }

    /** {"left": {"single": "volume_down", ...}, "right": {...}}, sides in the order left, right. */
    fun buttonsBySide(): Map<String, Map<String, String>> {
        val out = linkedMapOf<String, LinkedHashMap<String, String>>()
        for (side in Rail.BUTTON_SIDES.keys) {
            for ((key, action) in buttons) {
                if (key.substringBefore("_") == side) out.getOrPut(side) { linkedMapOf() }[key.substringAfter("_")] = action
            }
        }
        return out
    }

    /** The profile as a TOML file, readable by both versions. */
    fun toToml(header: String = ""): String {
        val sb = StringBuilder()
        if (header.isNotBlank()) sb.append(header.trimEnd()).append("\n\n")
        if (eqMode != null) {
            sb.append("[eq]\nmode = \"").append(eqMode).append("\"\n")
            if (eqMode == "custom") {
                sb.append("gains = [").append(gains.joinToString(", ") { num(it) }).append("]\n")
                sb.append("master = ").append(num(master, keepPoint = true)).append("\n")
            }
            sb.append("\n")
        }
        if (noiseMode != null) sb.append("[noise]\nmode = \"").append(noiseMode).append("\"\n\n")
        if (buttons.isNotEmpty()) {
            sb.append("[buttons]\n")
            for (side in Rail.BUTTON_SIDES.keys) for (g in Rail.BUTTON_GESTURES.keys) {
                buttons["${side}_$g"]?.let { sb.append("${side}_$g = \"").append(it).append("\"\n") }
            }
        }
        return sb.toString().trimEnd() + "\n"
    }

    companion object {
        private fun num(v: Double, keepPoint: Boolean = false): String =
            if (v == Math.floor(v) && !keepPoint && abs(v) < 1e9) v.toLong().toString() else v.toString()

        /**
         * Reads the small part of TOML profiles use: [sections], key = "string" | number | [numbers] | true/false,
         * and # comments. Throws IllegalArgumentException with the line number for anything else.
         */
        fun parseToml(text: String): Map<String, Map<String, Any>> {
            val out = linkedMapOf<String, LinkedHashMap<String, Any>>()
            var section = ""
            for ((i, raw) in text.lines().withIndex()) {
                val line = stripComment(raw).trim()
                if (line.isEmpty()) continue
                if (line.startsWith("[")) {
                    require(line.endsWith("]")) { "line ${i + 1}: unclosed section name" }
                    section = line.substring(1, line.length - 1).trim()
                    out.getOrPut(section) { linkedMapOf() }
                    continue
                }
                val eq = line.indexOf('=')
                require(eq > 0) { "line ${i + 1}: expected key = value" }
                val key = line.substring(0, eq).trim()
                val value = parseValue(line.substring(eq + 1).trim(), i + 1)
                out.getOrPut(section) { linkedMapOf() }[key] = value
            }
            return out
        }

        private fun stripComment(line: String): String {
            var inString = false
            for ((i, c) in line.withIndex()) {
                if (c == '"') inString = !inString
                if (c == '#' && !inString) return line.substring(0, i)
            }
            return line
        }

        private fun parseValue(v: String, lineNo: Int): Any = when {
            v.startsWith("\"") -> {
                require(v.length >= 2 && v.endsWith("\"")) { "line $lineNo: unclosed string" }
                v.substring(1, v.length - 1)
            }
            v.startsWith("[") -> {
                require(v.endsWith("]")) { "line $lineNo: lists must be on one line" }
                val inner = v.substring(1, v.length - 1).trim()
                if (inner.isEmpty()) emptyList<Double>()
                else inner.split(",").filter { it.isNotBlank() }.map {
                    it.trim().toDoubleOrNull() ?: throw IllegalArgumentException("line $lineNo: '$it' is not a number")
                }
            }
            v == "true" -> true
            v == "false" -> false
            else -> v.toDoubleOrNull() ?: throw IllegalArgumentException("line $lineNo: can't read '$v'")
        }

        fun fromToml(text: String): Profile {
            val t = parseToml(text)
            val eq = t["eq"].orEmpty()
            val noise = t["noise"].orEmpty()
            @Suppress("UNCHECKED_CAST")
            val gains = (eq["gains"] as? List<Double>) ?: listOf(0.0, 0.0, 0.0, 0.0, 0.0)
            return Profile(
                eqMode = eq["mode"] as? String,
                gains = gains,
                master = (eq["master"] as? Double) ?: 0.0,
                noiseMode = noise["mode"] as? String,
                buttons = t["buttons"].orEmpty().mapValues { it.value.toString() },
            )
        }
    }
}

/** What an apply found out about the earbuds. Mirrors Report in linux/railanc/profile.py. */
class ApplyReport {
    /** One earbud in use; [side] and [absent] say which, when the buttons told. */
    var alone = false
    var side: String? = null
    var absent: String? = null

    /** Everything the EQ check looked at was right already. */
    var healthy = false

    /** Earbuds found back on factory settings: left, right, connected, other. */
    val reset = ArrayList<String>()
}

private fun applyCustom(
    rail: RailAnc, curve: CustomEq, backup: ((EqBackup) -> String)?, say: (String) -> Unit, force: Boolean, report: ApplyReport,
): Boolean {
    val current = rail.readEq()
    val here = rail.holdsCustom(curve)
    var ok = true
    var other: Boolean? = null // null: only one earbud in use, or it could not be read
    var checked = "only one earbud in use"
    try {
        other = rail.otherHoldsCustom(curve)
        if (other != null) checked = "both earbuds checked"
    } catch (e: RailException) {
        ok = false
        checked = "other earbud not checked"
        say("Equalizer: checking the other earbud failed: ${e.message}")
    }
    if (!here && rail.connectedFactory) {
        report.reset.add("connected")
        say("Equalizer: the connected earbud had gone back to factory settings")
    }
    if (other == false && rail.otherFactory) {
        report.reset.add("other")
        say("Equalizer: the other earbud had gone back to factory settings")
    }
    if (here && other != false && !force) {
        report.healthy = ok
        if (current.mode == "custom") {
            say("Equalizer: custom curve already in place ($checked)")
            return ok
        }
        if (rail.selectStoredCustom(curve.gains)) {
            say("Equalizer: custom curve re-selected ($checked)")
            return ok
        }
    }
    val where = if (rail.alone) "the earbud in use" else "both earbuds"
    if (here && other == false && !rail.otherFactory) say("Equalizer: the other earbud has a different curve")
    if (backup != null) {
        val name = backup(rail.backupEq(java.time.LocalDateTime.now().withNano(0).toString().replace('T', ' ')))
        say("Equalizer: writing custom curve to $where (backup: $name)")
    } else {
        say("Equalizer: writing custom curve to $where")
    }
    if (here) rail.rewriteCustomEq(curve) else rail.writeCustomEq(curve)
    if (!rail.holdsCustom(curve) || (!rail.alone && rail.otherHoldsCustom(curve) != true)) {
        say("Equalizer: failed: $where did not keep the curve")
        return false
    }
    say("Equalizer: checked, $where hold${if (rail.alone) "s" else ""} the curve")
    return ok
}

/**
 * Send a profile to the earbuds. Returns true when everything was accepted: whatever fails is reported and the rest is
 * still tried, and the side that isn't in use is not a failure.
 * [backup], when given, receives the EQ memory before a custom curve is written and returns a name for it.
 * [force] writes a custom EQ even when both earbuds already report it.
 * [buttonsKnown]: these buttons went to both earbuds before, so they are only sent again if something is off.
 */
fun applyProfile(
    rail: RailAnc, prof: Profile, backup: ((EqBackup) -> String)? = null, force: Boolean = false, buttonsKnown: Boolean = false,
    report: ApplyReport = ApplyReport(), say: (String) -> Unit = {},
): Boolean {
    val problems = prof.check()
    if (problems.isNotEmpty()) throw RailException("the profile has problems: " + problems.joinToString("; "))
    var ok = true
    fun attempt(what: String, block: () -> Unit) = try {
        block()
    } catch (e: RailException) {
        ok = false
        say("$what: failed: ${e.message}")
    }
    when (prof.eqMode) {
        "custom" -> attempt("Equalizer") {
            ok = applyCustom(rail, CustomEq(prof.gains, prof.master), backup, say, force, report)
        }
        null -> {}
        else -> {
            say("Equalizer: ${prof.eqMode}")
            attempt("Equalizer") { rail.selectPreset(prof.eqMode) }
        }
    }
    if (prof.noiseMode != null) {
        say("Noise mode: ${prof.noiseMode}")
        attempt("Noise mode") { rail.setNoise(prof.noiseMode) }
        rail.s.drain(500)
    }
    val done = ArrayList<String>()
    val refused = LinkedHashMap<String, RailException>()
    for ((side, changes) in prof.buttonsBySide()) {
        try {
            val full = rail.setButtons(side, changes, trustRead = buttonsKnown && report.healthy && !rail.alone && !force)
            done.add(side)
            say("Buttons $side: " + full.entries.joinToString(", ") { "${it.key}=${it.value}" })
        } catch (e: RailException) {
            refused[side] = e
        }
    }
    // one side taken and the other refused this way: that one isn't in use (whatever the relay said a moment ago)
    val absent = refused.filterValues { it.status == STATUS_ABSENT }.keys.toList()
    if (done.size == 1 && absent.size == 1) {
        report.alone = true
        report.side = done[0]
        report.absent = absent[0]
        say("Buttons ${absent[0]}: that earbud isn't in use")
        refused.clear()
        if (rail.alone) report.reset.replaceAll { if (it == "connected") done[0] else it }
    }
    for ((side, e) in refused) {
        ok = false
        say("Buttons $side: failed: ${e.message}")
    }
    report.alone = report.alone || rail.alone
    return ok
}
