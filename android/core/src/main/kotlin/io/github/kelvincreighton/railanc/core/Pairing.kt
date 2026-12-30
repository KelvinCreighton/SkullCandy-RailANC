// What each earbud remembers about the devices it was paired with, for finding out why pairings get lost.
// Mirrors linux/railanc/pairing.py; both send the same frames.
//
// Pairing leaves a secret "link key" on both sides. If an earbud no longer has the key a phone or laptop holds,
// that device has to be paired again. Each earbud has its own memory, so this asks both and compares them.
//
// The keys themselves are secrets: they are never logged, shown or stored. Each becomes a short fingerprint (HMAC
// with a random salt that stays on this phone), enough to see "same key" or "different key". The frames that carry
// them are hidden from the session logs (Packet.describe).
//
// The three reads come from Airoha research (github.com/auracast-research/race-toolkit). The Rail ANC refuses keys
// and address (status 255) and answers the firmware one, seen 2026-12-30: every outcome, refusals included, is reported and none is an error.
package io.github.kelvincreighton.railanc.core

import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

fun fingerprint(salt: ByteArray, secret: ByteArray): String =
    Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(salt, "HmacSHA256")) }.doFinal(secret)
        .take(4).joinToString("") { "%02x".format(it.toInt() and 0xFF) }

class BudMemory(
    /** Fingerprints; null when the earbud didn't say ([keysNote] has why). */
    val keys: List<String>?,
    val keysNote: String,
    val role: String,
    /** Fingerprint of the earbud's own address: tells which earbud this is. */
    val ident: String,
    val firmware: String,
) {
    fun describe(): String {
        val k = keys?.let { "${it.size} [${it.joinToString(", ")}]" } ?: keysNote
        return "id $ident, role $role, firmware $firmware, pairing keys: $k"
    }
}

/** [other] is null when only one earbud is in use. */
class PairingMemory(val connected: BudMemory, val other: BudMemory?) {
    fun verdict(): String {
        if (other == null) return "only one earbud in use, nothing to compare"
        val a = connected.keys
        val b = other.keys
        if (a == null || b == null) return "can't compare the earbuds' pairing keys"
        return if (a.toSet() == b.toSet()) "both earbuds hold the same pairing keys" else "THE EARBUDS HOLD DIFFERENT PAIRING KEYS"
    }

    fun lines(): List<String> = listOf(
        "connected earbud: " + connected.describe(),
        "other earbud: " + (other?.describe() ?: "not in use"),
        verdict(),
    )
}

object Pairing {
    // status, count, reserved, then per device: address (6), key (16), 1 more
    private const val KEY_AT = 9
    private const val KEY_SIZE = 16
    private const val RECORD_STRIDE = 23

    fun parseKeys(p: Packet?, salt: ByteArray): Pair<List<String>?, String> {
        if (p == null) return null to "no answer"
        val d = p.payload
        if (d.isEmpty()) return null to "empty answer"
        if (d[0].toInt() != 0) return null to "refused (status ${d[0].toInt() and 0xFF})"
        if (d.size < 2) return null to "status only"
        val n = d[1].toInt() and 0xFF
        if (n > 16 || (n > 0 && d.size < KEY_AT + (n - 1) * RECORD_STRIDE + KEY_SIZE)) {
            return null to "unknown layout (${d.size} bytes, count $n)"
        }
        return (0 until n).map { i ->
            val at = KEY_AT + i * RECORD_STRIDE
            val key = d.copyOfRange(at, at + KEY_SIZE)
            if (key.all { it.toInt() == 0 } || key.all { it.toInt() == -1 }) "blank" else fingerprint(salt, key)
        } to ""
    }

    private fun read(rail: RailAnc, salt: ByteArray, dst: ByteArray?): BudMemory {
        fun ask(cmd: Int): Packet? = Packet(cmd).let {
            if (dst == null) rail.s.request(it, timeoutMs = 1000) else rail.s.requestRelayed(dst, it, timeoutMs = 1500)
        }
        var role = "?"
        var ident = "?"
        val a = ask(Race.BD_ADDRESS)
        if (a != null && a.status == 0 && a.payload.size >= 8) {
            role = (a.payload[1].toInt() and 0xFF).toString()
            ident = fingerprint(salt, a.payload.copyOfRange(2, 8))
        }
        val v = ask(Race.BUILD_VERSION)
        val firmware = v?.let { p ->
            p.payload.map { if (it in 32..126) it.toInt().toChar() else ' ' }.joinToString("").trim().replace(Regex(" +"), " ").ifEmpty { "status ${p.status}" }
        } ?: "?"
        val (keys, note) = parseKeys(ask(Race.LINK_KEYS), salt)
        return BudMemory(keys, note, role, ident, firmware)
    }

    /** Ask both earbuds. Only reads. */
    fun readMemory(rail: RailAnc, salt: ByteArray): PairingMemory {
        val connected = read(rail, salt, null)
        return PairingMemory(connected, rail.readPartner()?.let { read(rail, salt, it) })
    }
}
