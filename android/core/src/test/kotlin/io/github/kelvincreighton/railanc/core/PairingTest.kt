package io.github.kelvincreighton.railanc.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingTest {
    private fun rsp(id: Int, vararg b: Int) = Packet(id, bytesOf(*b), Race.TYPE_RESPONSE)

    @Test
    fun secretsStayOutOfTheLogs() {
        val secret = IntArray(22) { 0x40 + it }
        for (id in Race.PRIVATE) {
            val direct = rsp(id, 0, 1, 0, *secret)
            val relayed = Packet(Race.RELAY, bytesOf(5, 11) + direct.bytes(), Race.TYPE_INDICATION)
            val cut = Packet(Race.RELAY, relayed.payload.copyOf(relayed.payload.size - 3), Race.TYPE_INDICATION)
            for (p in listOf(direct, relayed, cut)) assertFalse(p.describe(), "40 41 42" in p.describe() || "50 51" in p.describe())
        }
        assertTrue("05 5B" in rsp(Race.BATTERY, 0).describe())
    }

    @Test
    fun oddAnswersAreReported() {
        val salt = "s".toByteArray()
        for (p in listOf(null, rsp(Race.LINK_KEYS), rsp(Race.LINK_KEYS, 0), rsp(Race.LINK_KEYS, 0xFF), rsp(Race.LINK_KEYS, 0, 0xF0), rsp(Race.LINK_KEYS, 0, 2, 0, 1))) {
            val (keys, note) = Pairing.parseKeys(p, salt)
            assertNull(keys)
            assertTrue(note.isNotEmpty())
        }
        assertEquals(emptyList<String>(), Pairing.parseKeys(rsp(Race.LINK_KEYS, 0, 0, 0), salt).first)
    }
}
