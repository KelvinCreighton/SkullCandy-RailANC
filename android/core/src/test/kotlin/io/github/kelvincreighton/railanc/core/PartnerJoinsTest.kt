package io.github.kelvincreighton.railanc.core

import kotlin.test.Test
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The announcement as the real earbuds sent it (2026-12-31). Mirrors PartnerJoins in linux/tests/test_railanc.py. */
class PartnerJoinsTest {
    private val joined = "055D0800000D000005090305"

    private fun rail(vararg frames: String): RailAnc {
        var now = 0L
        val queue = ArrayDeque(frames.map { f -> f.chunked(2).map { it.toInt(16).toByte() }.toByteArray() })
        val link = object : Link {
            override fun write(data: ByteArray) {}
            override fun read(timeoutMs: Long): ByteArray? = queue.removeFirstOrNull().also { if (it == null) now += maxOf(1, timeoutMs) }
            override fun close() {}
        }
        return RailAnc(Session(link, { now }))
    }

    @Test
    fun joinIsHeard() = assertTrue(rail(joined).partnerJoins(1000))

    @Test
    fun otherMessagesAndSilenceAreNotAJoin() = assertFalse(rail("055D0300010010", "055D0600000D00000305").partnerJoins(1000))

    @Test
    fun itStopsWhenTold() = assertFalse(rail(joined).partnerJoins(1000) { true })

    @Test
    fun aDisconnectIsNotMistakenForABusyChannel() {
        assertFailsWith<LinkLostException> { rail("").partnerJoins(1000) }
    }
}
