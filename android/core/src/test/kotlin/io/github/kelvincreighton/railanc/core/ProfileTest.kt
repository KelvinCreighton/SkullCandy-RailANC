package io.github.kelvincreighton.railanc.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertFalse
import org.junit.Test

class ProfileTest {
    @Test
    fun sharedProfilesReadAndAreValid() {
        val files = Spec.file("profiles").listFiles { f -> f.name.endsWith(".toml") }!!.sorted()
        assertTrue(files.size >= 3)
        for (f in files) {
            val p = Profile.fromToml(f.readText())
            assertEquals(f.name, emptyList<String>(), p.check())
            assertEquals(f.name, p, Profile.fromToml(p.toToml("# round trip")))
        }
    }

    @Test
    fun mySettings() {
        val p = Profile.fromToml(Spec.file("profiles/my-settings.toml").readText())
        assertEquals("custom", p.eqMode)
        assertEquals(List(5) { -12.0 }, p.gains)
        assertEquals("volume_down", p.buttons["left_single"])
        assertEquals("track_forward", p.buttons["right_hold"])
        assertEquals(listOf("left", "right"), p.buttonsBySide().keys.toList())
    }

    @Test
    fun problemsAreExplained() {
        val p = Profile(
            eqMode = "custom", gains = listOf(0.0, 0.0, 0.0), noiseMode = "loud",
            buttons = mapOf("left_wiggle" to "play_pause", "right_single" to "dance"),
        )
        assertEquals(4, p.check().size)
    }

    @Test
    fun tomlErrorsNameTheLine() {
        try {
            Profile.fromToml("[eq]\nmode = \"custom\"\ngains = [1, 2, x]\n")
            throw AssertionError("should fail")
        } catch (e: IllegalArgumentException) {
            assertTrue(e.message!!.startsWith("line 3"))
        }
    }

    @Test
    fun oneEarbudIsNoReasonToAlert() {
        val left = "Buttons left: failed: the earbuds refused setting the left buttons (status 254)"
        val right = left.replace("left", "right")
        val eq = "Equalizer: failed: the earbuds don't both hold the curve after writing it"
        assertTrue(onlyOneEarbud(false, listOf("Equalizer: custom curve already in place", left, "Buttons right: single=volume_up")))
        assertTrue(onlyOneEarbud(false, listOf(right)))
        assertTrue(onlyOneEarbud(true, listOf(eq, left)))
        assertFalse(onlyOneEarbud(false, listOf(left, right)))
        assertFalse(onlyOneEarbud(false, listOf(eq, left)))
        assertFalse(onlyOneEarbud(false, listOf(left.replace("254", "1"))))
        assertFalse(onlyOneEarbud(false, emptyList()))
    }
}
