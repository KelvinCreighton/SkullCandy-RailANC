package io.github.kelvincreighton.railanc.core

import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The EQ maths against Airoha's real library (spec/vectors/peq.json), like linux/tests PeqLibrary. */
class PeqTest {
    private val vectors = Spec.json("vectors/peq.json").jsonObject

    @Test
    fun peqVariantMatchesTheLibrary() {
        val cases = vectors.getValue("cases").jsonArray
        assertTrue(cases.size >= 30)
        for (e in cases) {
            val c = e.jsonObject
            val bands = c.getValue("bands").jsonArray.map { b ->
                val v = b.jsonArray.map { it.jsonPrimitive.double }
                AirohaPeqBand(v[0], v[1], v[2])
            }
            val master = c.getValue("master").jsonPrimitive.double
            val r = AirohaPeq.coefficients(c.getValue("fs").jsonPrimitive.double, bands, master)
            assertEquals(c.getValue("code").jsonPrimitive.int, r.code)
            assertEquals(c.getValue("shorts").jsonArray.map { it.jsonPrimitive.int }, r.shorts!!.map { it.toInt() })
            assertEquals(c.getValue("peak100").jsonPrimitive.int, (AirohaPeq.peakDb(bands, master) * 100).toInt())
        }
    }

    @Test
    fun serializeVariantMatchesTheLibrary() {
        // Skullcandy ships libnative-peq-serialize: Q as the width (given as a float), strict comparator.
        val hz = listOf(32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
        for (e in vectors.getValue("serialize").jsonArray) {
            val c = e.jsonObject
            val gains = c.getValue("gains").jsonArray.map { it.jsonPrimitive.double }
            val q = c.getValue("q").jsonArray.map { it.jsonPrimitive.double }
            val hex = c.getValue("hex").jsonPrimitive.content.lowercase()
            for (fs in c.getValue("rates").jsonArray.map { it.jsonPrimitive.double }) {
                val bands = hz.indices.map { AirohaPeqBand(hz[it].toDouble(), gains[it], q[it].toFloat().toDouble()) }
                val r = AirohaPeq.coefficients(fs, bands, c.getValue("master").jsonPrimitive.double, AirohaPeq.Library.SERIALIZE)
                val le = r.shorts!!.drop(1).joinToString("") { "%02x%02x".format(it.toInt() and 0xFF, (it.toInt() shr 8) and 0xFF) }
                assertTrue("$gains at $fs", hex.contains(le))
            }
        }
    }
}
