package io.github.kelvincreighton.railanc.core

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Single frames and payloads (spec/vectors/frames.json, written by the Python version). */
class FramesTest {
    private val frames = Spec.json("vectors/frames.json").jsonObject

    private fun JsonObject.s(k: String) = getValue(k).jsonPrimitive.content

    @Test
    fun customEqPayloads() {
        for (e in frames.getValue("custom_eq").jsonArray) {
            val c = e.jsonObject
            val gains = c.getValue("gains").jsonArray.map { it.jsonPrimitive.double }
            val curve = CustomEq(gains, c.getValue("master").jsonPrimitive.double)
            val label = "curve $gains"
            assertEquals(label, c.getValue("peak100").jsonPrimitive.int, curve.peak100())
            assertEquals(label, c.s("realtime"), curve.realtime().hex())
            assertEquals(label, c.s("ui_data"), curve.uiData().hex())
            assertEquals(label, c.s("ui_ext"), curve.uiExt().hex())
            assertEquals(label, c.s("sync_ui_frame"), Packet(Race.PEQ_SYNC_UI, curve.uiData() + le32(curve.peak100())).bytes().hex())
        }
    }

    @Test
    fun buttonFrames() {
        for (e in frames.getValue("buttons").jsonArray) {
            val b = e.jsonObject
            val map = b.getValue("map").jsonObject.mapValues { it.value.jsonPrimitive.content }
            assertEquals(b.s("frame"), Rail.buttonsFrame(b.s("side"), map).bytes().hex())
        }
    }

    @Test
    fun noiseFrames() {
        val want = frames.getValue("noise").jsonArray.associate { it.jsonObject.s("mode") to it.jsonObject.s("frame") }
        assertEquals(want["off"], Packet.of(Race.ANC, 0, Race.ANC_OFF, 1).bytes().hex())
        assertEquals(want["anc"], Packet.of(Race.ANC, 0, Race.ANC_ON, Rail.ANC_FILTER, Rail.ANC_TYPE, 1).bytes().hex())
    }

    @Test
    fun simpleCommands() {
        val c = frames.getValue("commands").jsonObject.mapValues { it.value.jsonPrimitive.content }
        val mine = mapOf(
            "chip_name" to Race.nvRead(Race.NV_CHIP_NAME),
            "battery" to Packet.of(Race.BATTERY, 0),
            "case_battery" to Packet(Race.CASE_BATTERY),
            "relay_dst" to Packet(Race.RELAY_DST),
            "relayed_battery" to Race.relay(bytesOf(5, 0x0B), Packet.of(Race.BATTERY, 0)),
            "eq_running_group" to Race.mmiGet(Race.MMI_PEQ),
            "noise_mode" to Race.mmiGet(Race.MMI_ANC),
            "anc_gain" to Packet.of(Race.ANC, 0, Race.ANC_GAIN_READ),
            "select_eq_group_2" to Race.mmiSetPeqGroup(2),
            "buttons_get_left" to Packet.of(Race.BUTTONS_GET, 1),
            "save_custom_eq" to Packet(Race.PEQ_SAVE_STATUS, bytesOf(0) + le16(Race.PEQ_COEF_BASE + Race.PEQ_CUSTOM_OFFSET)),
        )
        assertEquals(c.keys, mine.keys)
        for ((k, p) in mine) assertEquals(k, c[k], p.bytes().hex())
    }

    @Test
    fun strengthLevels() {
        for (e in frames.getValue("levels").jsonArray) {
            val l = e.jsonObject
            assertEquals(l.getValue("level").jsonPrimitive.double, Rail.dbToLevel(l.getValue("db").jsonPrimitive.double, l.s("mode")), 1e-3)
        }
    }

    @Test
    fun parserResyncsAndSplits() {
        val good = Packet.of(Race.MMI_GET, 0, 0, 0, 2).let { Packet(it.id, it.payload, Race.TYPE_RESPONSE) }.bytes()
        val p = Parser()
        assertEquals(0, p.feed(good.copyOfRange(0, 3)).size)
        val out = p.feed(good.copyOfRange(3, good.size) + bytesOf(0x99, 0x05) + good)
        assertEquals(2, out.size)
        assertEquals(2, out[1].data[0].toInt())
        assertNull(Race.unwrapRelay(out[0]))
        val parsed = Packet.parseHex("05 5B 05 00 00 0A 01 00 01")
        assertEquals(Race.NV_READ, parsed.id)
        assertEquals("01", parsed.data.hex())
    }
}
