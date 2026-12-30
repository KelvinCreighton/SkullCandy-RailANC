// Airoha RACE framing: the command protocol the Rail ANC's chip (Airoha AB1562) speaks.
// Mirrors linux/railanc/race.py; see docs/PROTOCOL.md for what each command is and whether it is verified.
//
// Frame:  05 <type> <length u16 LE> <command id u16 LE> <payload>
//         length counts the id and the payload. No checksum.
// Types:  5A command (expects a reply), 5B response, 5C command without response, 5D indication.
package io.github.kelvincreighton.railanc.core

object Race {
    const val START = 0x05
    const val TYPE_COMMAND = 0x5A
    const val TYPE_RESPONSE = 0x5B
    const val TYPE_COMMAND_NO_RESPONSE = 0x5C
    const val TYPE_INDICATION = 0x5D

    // Command ids
    const val PUSH_STATUS = 0x0006
    const val VOICE_CONTROL = 0x0001
    const val BUTTONS_SET = 0x0003
    const val BUTTONS_GET = 0x0007
    const val VOICE_LANGUAGE = 0x0009
    const val CASE_BATTERY = 0x000B
    const val MMI_SET = 0x0900
    const val MMI_GET = 0x0901
    const val PEQ_SAVE_STATUS = 0x09FD
    const val NV_READ = 0x0A00
    const val NV_WRITE = 0x0A01
    const val AGENT_CHANNEL = 0x0CD4
    const val BATTERY = 0x0CD6
    const val RELAY_DST = 0x0D00
    const val RELAY = 0x0D01
    const val PEQ_REALTIME = 0x0E03
    const val ANC = 0x0E06
    const val PEQ_SYNC_UI = 0x0E2B
    const val LINK_KEYS = 0x0CC0
    const val BD_ADDRESS = 0x0CD5
    const val BUILD_VERSION = 0x1E08
    const val FIRMWARE = 0x1C07
    const val SKU_READ = 0x0043
    const val SERIAL_READ = 0x0041

    const val MMI_PEQ = 0x0000
    const val MMI_ANC = 0x0005

    const val NV_NVDM_VERSION = 0x1001
    const val NV_CHIP_NAME = 0x1002
    const val NV_MODEL_NAME = 0x1003

    // PEQ NV keys
    const val PEQ_AUDIO_PATH = 0xF233
    const val PEQ_GROUP_BASE = 0xF234
    const val PEQ_COEF_BASE = 0xF260
    const val PEQ_AUDIO_PATH_V3 = 0xE401
    const val PEQ_GROUP_BASE_V3 = 0xE402
    const val PEQ_COEF_BASE_V3 = 0xE410
    const val PEQ_CUSTOM_OFFSET = 28
    const val PEQ_UI_DATA = 0xEF00
    const val PEQ_UI_EXT = 0xEF10
    const val PEQ_UI_PEAK = 0xEF20
    const val PEQ_READ_LENGTH = 1000
    const val PEQ_PARTNER_DST = 5

    // ANC sub-commands (payload of 0E06): 00 <sub> ...
    const val ANC_ON = 0x0A
    const val ANC_OFF = 0x0B
    const val ANC_GAIN_READ = 0x0D
    const val ANC_GAIN_WRITE = 0x0E

    val NAMES: Map<Int, String> = mapOf(
        0x0001 to "voice_control", 0x0003 to "buttons_set", 0x0006 to "push_status", 0x0007 to "buttons_get",
        0x0009 to "voice_language", 0x000B to "case_battery", 0x0041 to "serial_read", 0x0043 to "sku_read",
        0x0900 to "mmi_set", 0x0901 to "mmi_get", 0x09FD to "peq_save_status", 0x0A00 to "nv_read", 0x0A01 to "nv_write",
        0x0CD4 to "agent_channel", 0x0CD6 to "battery", 0x0D00 to "relay_dst", 0x0D01 to "relay", 0x0E03 to "peq_realtime",
        0x0E06 to "anc", 0x0E2B to "peq_sync_ui", 0x1C07 to "firmware", 0x2C82 to "config_set", 0x2C83 to "config_get",
        LINK_KEYS to "link_keys", BD_ADDRESS to "bd_address", BUILD_VERSION to "build_version",
    )

    /** Their answers hold pairing secrets or addresses: never logged. */
    val PRIVATE: Set<Int> = setOf(LINK_KEYS, BD_ADDRESS)
    val TYPE_NAMES: Map<Int, String> = mapOf(0x5A to "cmd", 0x5B to "rsp", 0x5C to "cmd-nr", 0x5D to "ind")

    fun nvRead(key: Int, length: Int = PEQ_READ_LENGTH): Packet = Packet(NV_READ, le16(key) + le16(length))
    fun nvWrite(key: Int, data: ByteArray): Packet = Packet(NV_WRITE, le16(key) + data)
    fun mmiGet(module: Int): Packet = Packet.of(MMI_GET, module and 0xFF, module shr 8)
    fun mmiSetPeqGroup(index: Int): Packet = Packet.of(MMI_SET, 0, 0, index)
    fun relay(dst: ByteArray, inner: Packet): Packet = Packet(RELAY, dst + inner.bytes())

    /** A relayed answer: indication 0D01 whose payload is the 2-byte destination, then the other earbud's frame. */
    fun unwrapRelay(p: Packet): Packet? {
        if (p.type != TYPE_INDICATION || p.id != RELAY || p.payload.size < 8) return null
        val raw = p.payload.copyOfRange(2, p.payload.size)
        val n = u16(raw, 2)
        if (raw.size < 4 + n || n < 2) return null
        return Packet(u16(raw, 4), raw.copyOfRange(6, 4 + n), raw[1].toInt() and 0xFF)
    }
}

fun u16(d: ByteArray, at: Int): Int = (d[at].toInt() and 0xFF) or ((d[at + 1].toInt() and 0xFF) shl 8)

fun i32(d: ByteArray, at: Int): Int =
    (d[at].toInt() and 0xFF) or ((d[at + 1].toInt() and 0xFF) shl 8) or
        ((d[at + 2].toInt() and 0xFF) shl 16) or ((d[at + 3].toInt() and 0xFF) shl 24)

fun le16(v: Int): ByteArray = byteArrayOf((v and 0xFF).toByte(), ((v shr 8) and 0xFF).toByte())

fun le32(v: Int): ByteArray = byteArrayOf(
    (v and 0xFF).toByte(), ((v shr 8) and 0xFF).toByte(), ((v shr 16) and 0xFF).toByte(), ((v shr 24) and 0xFF).toByte(),
)

fun bytesOf(vararg b: Int): ByteArray = ByteArray(b.size) { (b[it] and 0xFF).toByte() }

/** "05 5A 03 00", as Python's bytes.hex(" ").upper(). */
fun ByteArray.hex(): String = joinToString(" ") { "%02X".format(it.toInt() and 0xFF) }

fun hexBytes(text: String): ByteArray {
    val clean = text.replace(" ", "").replace(":", "")
    require(clean.length % 2 == 0) { "odd number of hex digits" }
    return ByteArray(clean.length / 2) { clean.substring(2 * it, 2 * it + 2).toInt(16).toByte() }
}

class Packet(val id: Int, val payload: ByteArray = ByteArray(0), val type: Int = Race.TYPE_COMMAND) {
    fun bytes(): ByteArray {
        val n = payload.size + 2
        require(n <= 0xFFFF) { "payload too long" }
        return bytesOf(Race.START, type) + le16(n) + le16(id) + payload
    }

    val moduled: Boolean get() = id == Race.MMI_GET || id == Race.MMI_SET

    /** Status byte of a response/indication (0 = OK); -1 when there is none. */
    val status: Int
        get() {
            if (type == Race.TYPE_COMMAND || type == Race.TYPE_COMMAND_NO_RESPONSE || id == Race.NV_READ) return -1
            val at = if (moduled) 2 else 0
            return if (at < payload.size) payload[at].toInt() and 0xFF else -1
        }

    /** What follows the status (and module id); for an NV read answer, the key's data. */
    val data: ByteArray
        get() {
            val p = payload
            if (type == Race.TYPE_COMMAND || type == Race.TYPE_COMMAND_NO_RESPONSE) return p
            if (id == Race.NV_READ) {
                if (p.size < 2) return ByteArray(0)
                val n = maxOf(0, minOf(u16(p, 0), p.size - 2))
                return p.copyOfRange(2, 2 + n)
            }
            if (moduled) return p.copyOfRange(minOf(3, p.size), p.size)
            return p.copyOfRange(minOf(1, p.size), p.size)
        }

    /** Whether this is an answer (direct or relayed) that must not be written down. */
    val private: Boolean
        get() = when {
            type == Race.TYPE_COMMAND || type == Race.TYPE_COMMAND_NO_RESPONSE -> false
            // also when the inner frame is cut short: look at its id, not at the whole
            id == Race.RELAY -> payload.size >= 8 && u16(payload, 6) in Race.PRIVATE
            else -> id in Race.PRIVATE
        }

    /** "[cmd nv_read] 05 5A ...": the same text as the Python version, so logs from both read alike. */
    fun describe(): String {
        val name = Race.NAMES[id] ?: "0x%04X".format(id)
        val t = Race.TYPE_NAMES[type] ?: "0x%x".format(type)
        if (private) return "[$t $name] (private answer, ${payload.size} bytes, not logged)"
        return "[$t $name] ${bytes().hex()}"
    }

    override fun toString(): String = describe()

    companion object {
        fun of(id: Int, vararg b: Int): Packet = Packet(id, bytesOf(*b))

        fun parseHex(text: String): Packet {
            val raw = hexBytes(text)
            require(raw.size >= 6 && raw[0].toInt() == Race.START) { "not a RACE frame (must start with 05)" }
            val n = u16(raw, 2)
            require(raw.size == 4 + n) { "length field says $n but frame carries ${raw.size - 4}" }
            return Packet(u16(raw, 4), raw.copyOfRange(6, raw.size), raw[1].toInt() and 0xFF)
        }
    }
}

/** Splits a byte stream into Packets by their length field; skips junk before a frame start. */
class Parser {
    private var buf = ByteArray(0)

    fun feed(data: ByteArray): List<Packet> {
        buf += data
        val out = ArrayList<Packet>()
        while (true) {
            val start = findStart()
            if (start == null) {
                buf = if (buf.isNotEmpty() && buf.last().toInt() == Race.START) byteArrayOf(Race.START.toByte()) else ByteArray(0)
                break
            }
            if (start > 0) buf = buf.copyOfRange(start, buf.size)
            if (buf.size < 6) break
            val n = u16(buf, 2)
            if (n < 2 || n > MAX_LENGTH) {
                buf = buf.copyOfRange(1, buf.size)
                continue
            }
            if (buf.size < 4 + n) break
            out.add(Packet(u16(buf, 4), buf.copyOfRange(6, 4 + n), buf[1].toInt() and 0xFF))
            buf = buf.copyOfRange(4 + n, buf.size)
        }
        return out
    }

    private fun findStart(): Int? {
        for (i in buf.indices) {
            if (buf[i].toInt() != Race.START) continue
            if (i + 1 >= buf.size || (buf[i + 1].toInt() and 0xFF) in TYPES) return i
        }
        return null
    }

    companion object {
        const val MAX_LENGTH = 1100
        private val TYPES = setOf(Race.TYPE_COMMAND, Race.TYPE_RESPONSE, Race.TYPE_COMMAND_NO_RESPONSE, Race.TYPE_INDICATION)
    }
}
