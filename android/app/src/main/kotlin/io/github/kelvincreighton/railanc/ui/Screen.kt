@file:OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)

package io.github.kelvincreighton.railanc.ui

import android.text.format.DateUtils
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import io.github.kelvincreighton.railanc.Conn
import io.github.kelvincreighton.railanc.EarbudsState
import io.github.kelvincreighton.railanc.LastResult
import io.github.kelvincreighton.railanc.core.Profile
import io.github.kelvincreighton.railanc.core.Rail
import kotlin.math.roundToInt

val ACTION_LABELS = linkedMapOf(
    "play_pause" to "Play / pause",
    "volume_up" to "Volume up",
    "volume_down" to "Volume down",
    "track_forward" to "Next track",
    "track_back" to "Previous track",
    "voice_assistant" to "Voice assistant",
    "stay_aware" to "Noise mode (Stay-Aware)",
    "spotify" to "Spotify Tap",
    "take_photo" to "Take a photo",
    "none" to "Nothing",
)
/** Short names for the buttons on the screen (the menu shows the full ones). */
val ACTION_SHORT = mapOf(
    "play_pause" to "Play/Pause", "volume_up" to "Vol +", "volume_down" to "Vol −", "track_forward" to "Next",
    "track_back" to "Previous", "voice_assistant" to "Assistant", "stay_aware" to "Noise mode", "spotify" to "Spotify",
    "take_photo" to "Photo", "none" to "Nothing",
)
val GESTURE_LABELS = linkedMapOf("single" to "Single tap", "double" to "Double tap", "triple" to "Triple tap", "hold" to "Press and hold")
val BAND_LABELS = listOf("Low · 60 Hz", "Low-mid · 250 Hz", "Mid · 1 kHz", "High-mid · 4 kHz", "High · 12 kHz")
val EQ_MODES = linkedMapOf("music" to "Music", "bass" to "Bass", "podcast" to "Podcast", "custom" to "Custom")

/** Everything the screen can ask for. */
interface Actions {
    fun retry()
    fun chooseDevice()
    fun setAutoApply(on: Boolean)
    fun link()
    fun applyNow()
    fun forceApply()
    fun changeProfile(p: Profile, part: Profile)
    fun startWith(p: Profile)
    fun setNoise(mode: String)
    fun dismissReset()
    fun importProfile()
    fun exportProfile()
    fun shareLog()
    fun askPermissions()
}

@Composable
fun Section(title: String, content: @Composable () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            content()
        }
    }
}

@Composable
fun EarbudsCard(st: EarbudsState, last: LastResult?, reset: Pair<String, Long>?, a: Actions) {
    Section(st.name ?: "Rail ANC") {
        val (dot, label) = when (st.conn) {
            Conn.CONNECTED -> Color(0xFF2E7D32) to "Connected"
            Conn.BUSY -> Color(0xFFF9A825) to "Busy: another app is using the earbuds"
            Conn.DISCONNECTED -> Color.Gray to "Not connected"
            Conn.BLUETOOTH_OFF -> Color.Gray to "Bluetooth is off"
            Conn.NO_PERMISSION -> Color(0xFFC62828) to "Needs the Nearby devices permission"
            Conn.NOT_CHOSEN -> Color.Gray to "No earbuds chosen"
            Conn.UNKNOWN -> Color.Gray to "Checking…"
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(10.dp).clip(CircleShape).background(dot))
            Spacer(Modifier.width(8.dp))
            Text(label, Modifier.weight(1f))
            when (st.conn) {
                Conn.NO_PERMISSION -> TextButton(onClick = a::askPermissions) { Text("Allow") }
                Conn.BUSY -> TextButton(onClick = a::retry) { Text("Retry") }
                Conn.NOT_CHOSEN -> TextButton(onClick = a::chooseDevice) { Text("Choose") }
                else -> TextButton(onClick = a::chooseDevice) { Text("Change") }
            }
        }
        if (st.battery.isNotEmpty()) {
            val buds = listOfNotNull(st.battery["connected_bud"], st.battery["other_bud"]).joinToString(" · ") { "$it%" }
            val case = st.battery["case"]?.let { "$it%" } ?: "not reported"
            Text("Earbuds $buds    Case $case", style = MaterialTheme.typography.bodyMedium)
        }
        st.working?.let {
            Text(it, style = MaterialTheme.typography.bodyMedium)
            LinearProgressIndicator(Modifier.fillMaxWidth())
        }
        st.problem?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
        if (last != null && st.working == null) {
            val ago = if (System.currentTimeMillis() - last.time < 60_000) "just now"
            else DateUtils.getRelativeTimeSpanString(last.time, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    (if (last.ok) "✓ " else "✗ ") + last.text + " · " + ago,
                    Modifier.weight(1f),
                    style = MaterialTheme.typography.bodySmall,
                    color = if (last.ok) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error,
                )
                if (!last.ok) TextButton(onClick = a::applyNow) { Text("Retry") }
            }
        }
        reset?.let { (bud, time) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "$bud had reset to factory settings (${DateUtils.formatDateTime(LocalContext.current, time, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME)}). " +
                        "Its pairings were probably lost too. To avoid repeated pairing requests, take both earbuds out and keep them connected for about 10 seconds.",
                    Modifier.weight(1f), style = MaterialTheme.typography.bodySmall,
                )
                TextButton(onClick = a::dismissReset) { Text("OK") }
            }
        }
    }
}

@Composable
fun AutoApplyCard(autoApply: Boolean, blocked: Boolean, busy: Boolean, hasProfile: Boolean, a: Actions) {
    Section("Apply my settings") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("Whenever the earbuds connect")
                Text(
                    "Your settings are sent a few seconds after the earbuds connect. Nothing runs in between.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Switch(checked = autoApply, onCheckedChange = a::setAutoApply, enabled = hasProfile)
        }
        if (autoApply && blocked) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Android blocked the last automatic apply. Linking RailANC to the earbuds allows it.",
                    Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error,
                )
                TextButton(onClick = { a.link() }) { Text("Link to earbuds") }
            }
        }
        Button(onClick = a::applyNow, enabled = !busy && hasProfile, modifier = Modifier.fillMaxWidth()) { Text("Apply now") }
        OutlinedButton(onClick = a::forceApply, enabled = !busy && hasProfile, modifier = Modifier.fillMaxWidth()) { Text("Force re-apply") }
        Text(
            "Use Force re-apply if one earbud sounds different: it rewrites a custom EQ on both, even if it looks right.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
fun StartCard(builtIns: List<String>, currentEq: Profile?, onPick: (Profile) -> Unit, load: (String) -> Profile, factory: Profile) {
    Section("Choose your starting settings") {
        Text(
            "Pick where to start; you can change everything below afterwards. Nothing is sent until you apply.",
            style = MaterialTheme.typography.bodySmall,
        )
        for (name in builtIns) {
            OutlinedButton(onClick = { onPick(load(name)) }, modifier = Modifier.fillMaxWidth()) { Text("Built-in profile: ${name.removeSuffix(".toml")}") }
        }
        if (currentEq != null) {
            OutlinedButton(onClick = { onPick(currentEq) }, modifier = Modifier.fillMaxWidth()) {
                Text("The earbuds' current EQ, factory touch controls")
            }
        }
        OutlinedButton(onClick = { onPick(factory) }, modifier = Modifier.fillMaxWidth()) { Text("Factory defaults") }
    }
}

@Composable
fun SoundCard(p: Profile, a: Actions) {
    Section("Sound (EQ)") {
        val mode = p.eqMode ?: "custom"
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
            EQ_MODES.entries.forEachIndexed { i, (key, label) ->
                SegmentedButton(
                    selected = mode == key,
                    onClick = {
                        val np = p.copy(eqMode = key)
                        a.changeProfile(np, Profile(eqMode = key, gains = p.gains, master = p.master))
                    },
                    shape = SegmentedButtonDefaults.itemShape(i, EQ_MODES.size),
                ) { Text(label, maxLines = 1) }
            }
        }
        if (mode == "custom") {
            p.gains.forEachIndexed { i, g ->
                var v by remember(p.gains) { mutableFloatStateOf(g.toFloat()) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(BAND_LABELS[i], Modifier.width(118.dp), style = MaterialTheme.typography.bodySmall)
                    Slider(
                        value = v,
                        onValueChange = { v = it.roundToInt().toFloat() },
                        onValueChangeFinished = {
                            val gains = p.gains.toMutableList().also { it[i] = v.toDouble() }
                            a.changeProfile(p.copy(gains = gains), Profile(eqMode = "custom", gains = gains, master = p.master))
                        },
                        valueRange = -12f..12f,
                        modifier = Modifier.weight(1f),
                    )
                    Text("%+d dB".format(v.roundToInt()), Modifier.width(52.dp), style = MaterialTheme.typography.bodySmall)
                }
            }
            TextButton(onClick = {
                val gains = List(5) { 0.0 }
                a.changeProfile(p.copy(gains = gains), Profile(eqMode = "custom", gains = gains, master = p.master))
            }) { Text("Flat") }
        }
    }
}

@Composable
fun ActionPicker(value: String, onPick: (String) -> Unit, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        OutlinedButton(
            onClick = { open = true },
            modifier = Modifier.fillMaxWidth(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 6.dp, vertical = 8.dp),
        ) {
            Text(ACTION_SHORT[value] ?: value, maxLines = 1, softWrap = false)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            for ((key, label) in ACTION_LABELS) {
                DropdownMenuItem(text = { Text(label) }, onClick = { open = false; onPick(key) })
            }
        }
    }
}

@Composable
fun ControlsCard(p: Profile, a: Actions) {
    Section("Touch controls") {
        Row {
            Spacer(Modifier.width(104.dp))
            Text("Left", Modifier.weight(1f), fontWeight = FontWeight.Medium)
            Text("Right", Modifier.weight(1f), fontWeight = FontWeight.Medium)
        }
        for ((g, label) in GESTURE_LABELS) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(label, Modifier.width(98.dp), style = MaterialTheme.typography.bodySmall)
                for (side in Rail.BUTTON_SIDES.keys) {
                    val now = p.buttons["${side}_$g"] ?: Rail.BUTTON_DEFAULTS.getValue(g)
                    ActionPicker(now, { action ->
                        // the earbuds take one earbud's whole map at a time, so the profile keeps all four gestures
                        val sideMap = Rail.BUTTON_GESTURES.keys.associate { gg ->
                            "${side}_$gg" to (if (gg == g) action else p.buttons["${side}_$gg"] ?: Rail.BUTTON_DEFAULTS.getValue(gg))
                        }
                        a.changeProfile(p.copy(buttons = p.buttons + sideMap), Profile(buttons = sideMap))
                    }, Modifier.weight(1f))
                }
            }
        }
        Text(
            "The earbuds can't report their touch controls, so these are always sent whole.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
fun NoiseCard(st: EarbudsState, a: Actions) {
    Section("Noise") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Noise cancelling", Modifier.weight(1f))
            Switch(
                checked = st.ancMode == "anc",
                onCheckedChange = { a.setNoise(if (it) "anc" else "off") },
                enabled = st.conn == Conn.CONNECTED && st.working == null,
            )
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Stay-Aware", Modifier.weight(1f), color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text("not supported yet", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Text(
            "A quick switch only: it isn't part of your settings, so it never overrides what you pick on the earbuds.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
fun BottomRow(a: Actions, about: () -> Unit) {
    Column(Modifier.fillMaxWidth()) {
        HorizontalDivider()
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
            TextButton(onClick = a::importProfile) { Text("Import") }
            TextButton(onClick = a::exportProfile) { Text("Export") }
            TextButton(onClick = a::shareLog) { Text("Share log") }
            TextButton(onClick = about) { Text("About") }
        }
    }
}

@Composable
fun AboutDialog(version: String, selfCheck: String?, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        confirmButton = { TextButton(onClick = onClose) { Text("Close") } },
        title = { Text("RailANC $version") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Free, open-source control of Skullcandy Rail ANC earbuds. No account, no internet: this app has no network permission.")
                Text("github.com/KelvinCreighton/SkullCandy-RailANC")
                Text("Licence: GNU GPL v3. The protocol and the EQ maths come from PairFree (github.com/Omega-Destroyer/PairFree).")
                Text("Not affiliated with Skullcandy or Airoha.")
                selfCheck?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
        },
    )
}

@Composable
fun DeviceDialog(names: List<Pair<String, String>>, onPick: (String) -> Unit, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        confirmButton = { TextButton(onClick = onClose) { Text("Cancel") } },
        title = { Text("Which earbuds?") },
        text = {
            Column {
                if (names.isEmpty()) Text("No paired devices. Pair the earbuds in Android's Bluetooth settings first.")
                for ((address, name) in names) {
                    TextButton(onClick = { onPick(address) }, modifier = Modifier.fillMaxWidth()) { Text(name) }
                }
            }
        },
    )
}

@Composable
fun Screen(
    st: EarbudsState,
    last: LastResult?,
    reset: Pair<String, Long>?,
    autoApply: Boolean,
    blocked: Boolean,
    profile: Profile?,
    builtIns: List<String>,
    loadBuiltIn: (String) -> Profile,
    factory: Profile,
    version: String,
    selfCheck: () -> String?,
    devices: () -> List<Pair<String, String>>,
    pickDevice: (String) -> Unit,
    a: Actions,
    showDevices: Boolean,
    setShowDevices: (Boolean) -> Unit,
) {
    var about by remember { mutableStateOf(false) }
    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("RailANC", style = MaterialTheme.typography.headlineSmall)
        EarbudsCard(st, last, reset, a)
        if (profile == null) {
            val current = st.eq?.let { eq ->
                if (eq.mode == "custom" && eq.gains != null) factory.copy(eqMode = "custom", gains = eq.gains!!)
                else if (eq.mode in Rail.EQ_PRESETS) factory.copy(eqMode = eq.mode) else null
            }
            StartCard(builtIns, current, a::startWith, loadBuiltIn, factory)
        } else {
            AutoApplyCard(autoApply, blocked, st.working != null, true, a)
            SoundCard(profile, a)
            ControlsCard(profile, a)
        }
        NoiseCard(st, a)
        BottomRow(a) { about = true }
        Spacer(Modifier.height(24.dp))
    }
    if (about) AboutDialog(version, selfCheck()) { about = false }
    if (showDevices) DeviceDialog(devices(), { pickDevice(it); setShowDevices(false) }) { setShowDevices(false) }
}
