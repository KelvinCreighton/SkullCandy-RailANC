package io.github.kelvincreighton.railanc.core

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * A fake connection that plays one conversation from spec/vectors/conversations: every frame the code sends
 * must be the next TX line, and it answers with the RX lines that follow. Time is simulated, so waiting for
 * an answer that never comes costs nothing.
 */
class ReplayLink(private val name: String, text: String) : Link {
    private val script = ArrayList<Pair<ByteArray, ByteArray>>() // TX bytes, then all RX bytes up to the next TX
    var sent = 0
        private set
    private val incoming = ArrayDeque<ByteArray>()
    var now = 0L

    init {
        for (line in text.lines()) {
            if (line.isBlank() || line.startsWith("#")) continue
            val bytes = hexBytes(line.substringAfter("] "))
            when (line.substringBefore(" ")) {
                "TX" -> script.add(bytes to ByteArray(0))
                "RX" -> script[script.size - 1] = script.last().first to (script.last().second + bytes)
                else -> fail("$name: bad line $line")
            }
        }
    }

    val total: Int get() = script.size

    override fun write(data: ByteArray) {
        assertTrue("$name: sent more frames than the conversation has: ${data.hex()}", sent < script.size)
        val (want, answers) = script[sent]
        assertEquals("$name: frame $sent", want.hex(), data.hex())
        sent++
        if (answers.isNotEmpty()) {
            // hand the answer over in two pieces, as a real socket may
            incoming.add(answers.copyOfRange(0, answers.size / 2))
            incoming.add(answers.copyOfRange(answers.size / 2, answers.size))
        }
    }

    override fun read(timeoutMs: Long): ByteArray? {
        incoming.removeFirstOrNull()?.let { return it }
        now += timeoutMs
        return null
    }

    override fun close() {}
}

class ConversationTest {
    private val index = Spec.json("vectors/conversations/index.json").jsonObject

    private fun num(e: JsonElement) = e.jsonPrimitive.double

    private fun check(name: String, got: Map<String, Any?>, want: JsonObject) {
        for ((k, v) in want) {
            assertTrue("$name: $k not reported", k in got)
            val g = got[k]
            when {
                v is JsonPrimitive && v.isString -> assertEquals("$name: $k", v.content, g)
                v is JsonPrimitive && (v.content == "true" || v.content == "false") -> assertEquals("$name: $k", v.boolean, g)
                v is JsonPrimitive -> assertEquals("$name: $k", num(v), (g as Number).toDouble(), 0.01)
                v is JsonObject && g is Map<*, *> -> {
                    assertEquals("$name: $k", v.keys, g.keys)
                    for ((kk, vv) in v) {
                        val gv = g[kk]
                        if (gv is Number) assertEquals("$name: $k.$kk", num(vv), gv.toDouble(), 0.01)
                        else assertEquals("$name: $k.$kk", vv.jsonPrimitive.content, gv)
                    }
                }
                else -> {
                    val list = v.jsonArray.map { num(it) }
                    @Suppress("UNCHECKED_CAST")
                    val gl = g as List<Double>
                    assertEquals("$name: $k", list.size, gl.size)
                    list.zip(gl).forEach { (a, b) -> assertEquals("$name: $k", a, b, 0.01) }
                }
            }
        }
    }

    @Test
    fun everyConversationReplays() {
        val conversations = index.getValue("conversations").jsonArray
        assertTrue(conversations.size >= 12)
        for (e in conversations) {
            val c = e.jsonObject
            val name = c.getValue("file").jsonPrimitive.content
            val link = ReplayLink(name, Spec.file("vectors/conversations/$name").readText())
            val rail = RailAnc(Session(link, clock = { link.now }))
            for (st in c.getValue("steps").jsonArray.map { it.jsonObject }) {
                val want = st["expect"]?.jsonObject ?: JsonObject(emptyMap())
                val got: Map<String, Any?> = when (val step = st.getValue("do").jsonPrimitive.content) {
                    "status" -> rail.status().let { s ->
                        mapOf(
                            "chip" to s.chip, "battery" to s.battery, "anc_mode" to s.ancMode, "anc_raw" to s.ancRaw,
                            "level_db" to s.levelDb, "eq_mode" to s.eq.mode, "eq_gains" to s.eq.gains,
                            "eq_group" to s.eq.group, "eq_groups" to s.eq.groups,
                        )
                    }
                    "pairing" -> Pairing.readMemory(rail, "test".toByteArray()).let {
                        mapOf(
                            "verdict" to it.verdict(), "firmware" to it.connected.firmware,
                            "connected_keys" to it.connected.keys!!.joinToString(" "), "other_keys" to it.other!!.keys!!.joinToString(" "),
                        )
                    }
                    "read_eq" -> rail.readEq().let { mapOf("eq_mode" to it.mode, "eq_gains" to it.gains) }
                    "preset" -> { rail.selectPreset(st.getValue("name").jsonPrimitive.content); emptyMap() }
                    "buttons" -> mapOf(
                        "written" to rail.setButtons(
                            st.getValue("side").jsonPrimitive.content,
                            st.getValue("set").jsonObject.mapValues { it.value.jsonPrimitive.content },
                        ),
                    )
                    "noise" -> mapOf(
                        "ok" to try {
                            rail.setNoise(st.getValue("mode").jsonPrimitive.content); true
                        } catch (_: RailException) {
                            false
                        },
                    )
                    "apply" -> {
                        val prof = Profile.fromToml(Spec.file("profiles/" + st.getValue("profile").jsonPrimitive.content).readText())
                        val report = ApplyReport()
                        fun flag(key: String) = st[key]?.jsonPrimitive?.boolean ?: false
                        val ok = applyProfile(rail, prof, { "test" }, flag("force"), flag("buttons_known"), report)
                        mapOf("ok" to ok, "side" to report.side, "reset" to report.reset.joinToString(" "))
                    }
                    else -> fail("unknown step $step").let { emptyMap() }
                }
                check(name, got, want)
            }
            assertEquals("$name: frames left unsent", link.total, link.sent)
        }
    }
}
