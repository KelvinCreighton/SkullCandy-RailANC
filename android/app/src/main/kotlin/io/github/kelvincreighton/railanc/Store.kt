package io.github.kelvincreighton.railanc

import android.content.Context
import io.github.kelvincreighton.railanc.core.Profile
import io.github.kelvincreighton.railanc.core.Rail
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import java.io.File

/** The result of the last apply, shown on the screen and the tile. */
data class LastResult(val time: Long, val ok: Boolean, val text: String, val trigger: String)

/**
 * What RailANC remembers: the earbuds' address, whether auto-apply is on, the last result, and the profile.
 * The profile is a TOML file in the same format as the Linux version (spec/profiles/).
 */
class Store(private val context: Context) {
    private val prefs = context.getSharedPreferences("railanc", Context.MODE_PRIVATE)
    private val profileFile = File(context.filesDir, "profile.toml")

    var address: String?
        get() = prefs.getString("address", null)
        set(v) = prefs.edit().putString("address", v).apply()

    private val _autoApply = MutableStateFlow(prefs.getBoolean("auto_apply", false))
    val autoApply: StateFlow<Boolean> = _autoApply

    fun setAutoApply(on: Boolean) {
        prefs.edit().putBoolean("auto_apply", on).apply()
        _autoApply.value = on
    }

    /** Whether Android refused the last automatic apply. Linking the earbuds (CompanionLink) is the remedy. */
    private val _startBlocked = MutableStateFlow(prefs.getBoolean("start_blocked", false))
    val startBlocked: StateFlow<Boolean> = _startBlocked

    fun setStartBlocked(on: Boolean) {
        prefs.edit().putBoolean("start_blocked", on).apply()
        _startBlocked.value = on
    }

    /** Whether the last apply reached one earbud only, so the other still has to get its settings. */
    var onlyOne: Boolean
        get() = prefs.getBoolean("only_one", false)
        set(v) = prefs.edit().putBoolean("only_one", v).apply()

    /** The buttons last sent with both earbuds in use, as text; null when unsure. */
    var buttonsOnBoth: String?
        get() = prefs.getString("buttons_on_both", null)
        set(v) = prefs.edit().putString("buttons_on_both", v).apply()

    /** The earbuds have refused to say which pairings they hold (the Rail ANC does): no use asking each time. */
    var keysRefused: Boolean
        get() = prefs.getBoolean("keys_refused", false)
        set(v) = prefs.edit().putBoolean("keys_refused", v).apply()

    /** When an earbud was last found back on factory settings, and which; until the person dismisses it. */
    private val _reset = MutableStateFlow(prefs.getString("reset_bud", null)?.let { it to prefs.getLong("reset_time", 0) })
    val reset: StateFlow<Pair<String, Long>?> = _reset

    fun setReset(bud: String?) {
        val now = System.currentTimeMillis()
        prefs.edit().putString("reset_bud", bud).putLong("reset_time", now).apply()
        _reset.value = bud?.let { it to now }
    }

    private val _last = MutableStateFlow(
        if (prefs.contains("last_time")) {
            LastResult(
                prefs.getLong("last_time", 0), prefs.getBoolean("last_ok", false),
                prefs.getString("last_text", "") ?: "", prefs.getString("last_trigger", "") ?: "",
            )
        } else {
            null
        },
    )
    val last: StateFlow<LastResult?> = _last

    fun setLast(r: LastResult) {
        prefs.edit().putLong("last_time", r.time).putBoolean("last_ok", r.ok).putString("last_text", r.text)
            .putString("last_trigger", r.trigger).apply()
        _last.value = r
    }

    /** Null until the person picks their starting settings (first run). */
    private val _profile = MutableStateFlow(readProfile())
    val profile: StateFlow<Profile?> = _profile

    private fun readProfile(): Profile? = try {
        if (profileFile.exists()) Profile.fromToml(profileFile.readText()) else null
    } catch (_: IllegalArgumentException) {
        null
    }

    fun saveProfile(p: Profile) {
        profileFile.writeText(p.toToml("# RailANC profile (same format as the Linux version: spec/profiles/)"))
        _profile.value = p
    }

    fun profileText(): String = profileFile.takeIf { it.exists() }?.readText() ?: ""

    /** The profiles that ship with the app (spec/profiles in the repository), by file name. */
    fun builtInProfiles(): List<String> =
        context.assets.list("profiles").orEmpty().filter { it.endsWith(".toml") }.sortedWith(compareBy({ it.startsWith("example") }, { it }))

    fun builtInProfile(name: String): Profile =
        Profile.fromToml(context.assets.open("profiles/$name").bufferedReader().use { it.readText() })

    companion object {
        /** The out-of-the-box settings: Music EQ and Skullcandy's default touch controls on both sides. */
        val FACTORY = Profile(
            eqMode = "music",
            buttons = Rail.BUTTON_SIDES.keys.flatMap { side -> Rail.BUTTON_DEFAULTS.map { (g, a) -> "${side}_$g" to a } }.toMap(),
        )
    }
}
