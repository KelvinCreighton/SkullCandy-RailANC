// A RACE conversation over one byte channel. Mirrors RaceSession in linux/railanc/transport.py:
// the same request/answer matching, the same handling of the Rail ANC's quirks, the same log lines.
package io.github.kelvincreighton.railanc.core

import java.io.IOException

/** The byte channel to the earbuds: a Bluetooth socket on the phone, a scripted fake in the tests. */
interface Link {
    fun write(data: ByteArray)

    /** Bytes received within [timeoutMs], or null if nothing came. Throws IOException when the channel is gone. */
    fun read(timeoutMs: Long): ByteArray?

    fun close()
}

/** Milliseconds; replaceable so the tests don't have to wait for real timeouts. */
fun interface Clock {
    fun now(): Long
}

open class BtException(message: String) : IOException(message)

/** The control channel was open and then went away: the earbuds disconnected, not another app in the way. */
class LinkLostException(message: String) : BtException(message)

class Session(
    private val link: Link,
    private val clock: Clock = Clock { System.nanoTime() / 1_000_000 },
    private val log: (String) -> Unit = {},
) {
    private val parser = Parser()
    private val pending = ArrayList<Packet>() // received, not yet consumed
    private val t0 = clock.now()

    fun note(text: String) = log("%8.3f %s".format((clock.now() - t0) / 1000.0, text))

    fun send(p: Packet) {
        note("TX ${p.describe()}")
        link.write(p.bytes())
    }

    private fun pump(timeoutMs: Long) {
        val data = link.read(maxOf(0L, timeoutMs)) ?: return
        if (data.isEmpty()) throw LinkLostException("the earbuds closed the connection")
        for (p in parser.feed(data)) {
            note("RX ${p.describe()}")
            pending.add(p)
        }
    }

    /** First received packet for which [match] is true (others stay pending). */
    fun waitFor(timeoutMs: Long = 3000, match: (Packet) -> Boolean): Packet? {
        val deadline = clock.now() + timeoutMs
        while (true) {
            val i = pending.indexOfFirst(match)
            if (i >= 0) return pending.removeAt(i)
            val left = deadline - clock.now()
            if (left <= 0) return null
            pump(minOf(left, 250))
        }
    }

    /** Send a command and wait for the response with the same id. */
    fun request(p: Packet, timeoutMs: Long = 3000): Packet? {
        send(p)
        return waitFor(timeoutMs) { it.type == Race.TYPE_RESPONSE && it.id == p.id }
    }

    /**
     * Send a command whose data comes back as a separate indication after the status-only response
     * (the Rail ANC's battery read, 2026-12-12). Returns (response, indication).
     */
    fun requestIndication(p: Packet, timeoutMs: Long = 1500): Pair<Packet?, Packet?> {
        val rsp = request(p)
        if (rsp == null || rsp.status !in setOf(0, -1)) return rsp to null
        val ind = waitFor(timeoutMs) { it.type == Race.TYPE_INDICATION && it.id == p.id }
        return rsp to ind
    }

    /**
     * Send a command to the *other* earbud through the one we are connected to; return its answer
     * (with [indication]: its follow-up indication instead of the status-only response).
     */
    fun requestRelayed(dst: ByteArray, inner: Packet, timeoutMs: Long = 4000, indication: Boolean = false): Packet? {
        send(Race.relay(dst, inner))
        val want = if (indication) Race.TYPE_INDICATION else Race.TYPE_RESPONSE
        val q = waitFor(timeoutMs) { q ->
            when {
                q.type == Race.TYPE_RESPONSE && q.id == Race.RELAY && q.status !in setOf(0, -1) -> true // relay refused
                q.type == Race.TYPE_INDICATION && q.id == Race.RELAY -> {
                    val u = Race.unwrapRelay(q)
                    u != null && u.id == inner.id && u.type == want
                }
                else -> false
            }
        } ?: return null
        if (q.type == Race.TYPE_RESPONSE) {
            note("relay refused with status ${q.status}")
            return null
        }
        return Race.unwrapRelay(q)
    }

    fun drain(ms: Long = 300): List<Packet> {
        val end = clock.now() + ms
        while (clock.now() < end) pump(end - clock.now())
        val got = ArrayList(pending)
        pending.clear()
        return got
    }

    fun close() {
        try {
            link.close()
        } finally {
            note("closed")
        }
    }
}
