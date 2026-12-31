"""Tests: run with  python3 -m unittest discover -s tests  (from the project folder)."""

import contextlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT.parent / "spec"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from railanc import btsnoop, device, peq, race  # noqa: E402
from fake_earbuds import F260, FakeSession  # noqa: E402

VECTORS = json.loads((SPEC / "vectors" / "peq.json").read_text())
FAST = os.environ.get("RAILANC_FAST_TESTS") == "1"


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


class PeqLibrary(unittest.TestCase):
    """The coefficient port against the real Airoha library's output."""

    def test_peq_variant_matches_library(self):
        cases = VECTORS["cases"][:5] if FAST else VECTORS["cases"]
        for c in cases:
            bands = [peq.Band(*b) for b in c["bands"]]
            r = peq.coefficients(c["fs"], bands, c["master"])
            self.assertEqual(c["code"], r.code)
            self.assertEqual(c["shorts"], r.shorts)
            self.assertEqual(c["peak100"], int(peq.peak_db(bands, c["master"]) * 100))

    def test_serialize_variant_matches_library(self):
        # Skullcandy ships libnative-peq-serialize: Q as the width, strict comparator.
        hz = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
        for c in VECTORS["serialize"][: 1 if FAST else None]:
            for fs in c["rates"]:
                bands = [peq.Band(float(h), float(g), f32(q)) for h, g, q in zip(hz, c["gains"], c["q"])]
                r = peq.coefficients(float(fs), bands, c["master"], peq.Library.SERIALIZE)
                le = b"".join(struct.pack("<h", s) for s in r.shorts[1:]).hex()
                self.assertIn(le, c["hex"], f"{c['gains']} at {fs}")


class Frames(unittest.TestCase):
    """Byte strings PairFree read from the Skullcandy app (docs/skullcandy/PROTOCOL.md)."""

    def hexof(self, p):
        return race.hexs(p.bytes())

    def test_framing(self):
        self.assertEqual("05 5A 03 00 07 00 01", self.hexof(race.Packet.of(race.BUTTONS_GET, 1)))
        self.assertEqual("05 5A 06 00 00 0A 02 10 E8 03", self.hexof(race.nv_read(race.NV_CHIP_NAME)))
        p = race.Packet.parse_hex("05 5B 05 00 00 0A 01 00 01")
        self.assertEqual((race.NV_READ, b"\x01"), (p.id, p.data))

    def test_anc_frames(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.set_noise("anc")   # HW-OK 2026-12-12
        rail.set_noise("off")   # HW-OK 2026-12-12
        rail.aware_filter, rail.aware_type = 9, 0  # as learned from the earbuds (example values)
        rail.set_noise("aware")
        sent = [self.hexof(p) for p in sess.sent]
        self.assertEqual(["05 5A 07 00 06 0E 00 0A 03 00 01", "05 5A 05 00 06 0E 00 0B 01", "05 5A 07 00 06 0E 00 0A 09 00 01"], sent)

    def test_gain_frame(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.set_level(100, "anc")  # 0 dB
        self.assertEqual("05 5A 0C 00 06 0E 00 0E 00 00 00 00 00 00 00 00", self.hexof(sess.sent[-1]))
        rail.set_level(0, "anc")  # -20 dB = -2000 = F8 30
        self.assertEqual("05 5A 0C 00 06 0E 00 0E F8 30 F8 30 F8 30 F8 30", self.hexof(sess.sent[-1]))

    def test_level_round_trip(self):
        for mode in ("anc", "aware"):
            for lvl in (0, 10, 50, 77, 100):
                self.assertAlmostEqual(lvl, device.db_to_level(device.level_to_db(lvl, mode), mode), places=6)

    def test_parser_resyncs(self):
        ps = race.Parser()
        good = race.Packet(race.BATTERY, b"\x00\x00\x50", race.TYPE_RESPONSE).bytes()
        out = ps.feed(b"\xff\x00" + good[:3])
        self.assertEqual([], out)
        out = ps.feed(good[3:] + good)
        self.assertEqual(2, len(out))


class Conversations(unittest.TestCase):
    def test_status(self):
        sess = FakeSession()
        st = device.RailAnc(sess).status()
        self.assertEqual("AB1562", st.family)
        self.assertEqual("music", st.eq["mode"])
        self.assertEqual({"connected_bud": 80, "other_bud": 80, "case": 55}, st.battery)
        self.assertEqual("off", st.anc_mode)
        self.assertEqual({"single": "play_pause", "double": "track_forward", "triple": "stay_aware", "hold": "spotify"},
                         device.button_names(st.buttons["left"]))

    def test_preset(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.select_preset("podcast")
        self.assertEqual(3, sess.agent.group)
        self.assertEqual("podcast", rail.read_eq()["mode"])
        rail.select_preset("bass")
        self.assertEqual("bass", rail.read_eq()["mode"])
        # a preset touches no NV key
        self.assertFalse(any(p.id == race.NV_WRITE for p in sess.sent))

    def test_custom_eq_write_and_read_back(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        gains = [4.0, 2.0, 0.0, -1.5, 3.0]
        rail.write_custom_eq(device.CustomEq(gains))
        coef_key = F260 + race.PEQ_CUSTOM_OFFSET
        for bud in (sess.agent, sess.partner):
            subset = bud.nv[0xF234]
            self.assertEqual(4, race.u16(subset, 0))
            self.assertIn(race.le16(coef_key), subset)
            self.assertIn(race.PEQ_UI_DATA, bud.nv)
            self.assertIn(coef_key, bud.nv)
        self.assertEqual(4, sess.agent.group)
        eq = rail.read_eq()
        self.assertEqual("custom", eq["mode"])
        self.assertEqual(gains, eq["gains"])
        # every NV write went to the other earbud first, then this one
        writes = [p for p in sess.sent if p.id in (race.NV_WRITE, race.RELAY)]
        self.assertEqual(race.RELAY, writes[0].id)

    def test_second_custom_write_reuses_the_slot(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.write_custom_eq(device.CustomEq([1, 1, 1, 1, 1]))
        rail.write_custom_eq(device.CustomEq([-3, 0, 2, 0, 5]))
        self.assertEqual(4, race.u16(sess.agent.nv[0xF234], 0))
        self.assertEqual([-3, 0, 2, 0, 5], rail.read_eq()["gains"])

    def test_custom_goes_to_one_earbud_when_alone(self):
        sess = FakeSession(partner=False)
        device.RailAnc(sess).write_custom_eq(device.CustomEq([5, 0, 0, 0, 0]))
        self.assertTrue(any(p.id == race.NV_WRITE for p in sess.sent))
        self.assertFalse(any(p.id == race.RELAY for p in sess.sent))

    def test_nothing_is_written_when_the_earbuds_dont_say_who_is_there(self):
        sess = FakeSession()
        ask = sess.request
        sess.request = lambda p, timeout=3.0: None if p.id == race.RELAY_DST else ask(p, timeout)
        with self.assertRaises(device.RailError):
            device.RailAnc(sess).write_custom_eq(device.CustomEq([0, 0, 0, 0, 0]))
        self.assertFalse(any(p.id == race.NV_WRITE for p in sess.sent))

    def test_backup_and_restore(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        before = dict(sess.agent.nv), dict(sess.partner.nv)
        with tempfile.TemporaryDirectory() as tmp:
            f = rail.backup_eq(Path(tmp))
            rail.write_custom_eq(device.CustomEq([5, 0, 0, 0, 5]))
            self.assertNotEqual(before[0], sess.agent.nv)
            rail.restore_eq(json.loads(f.read_text()))
        for bud, nv in ((sess.agent, before[0]), (sess.partner, before[1])):
            for k, v in nv.items():
                self.assertEqual(v, bud.nv.get(k), f"key {k:04X}")
        self.assertEqual(1, sess.agent.group)

    def test_button_change(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.set_button("right", "double", "volume_up")
        names = device.button_names(rail.buttons(2))
        self.assertEqual("volume_up", names["double"])
        self.assertEqual("play_pause", names["single"])
        # the double press carries state 0E, the others 08 (the app's own bytes)
        w = [p for p in sess.sent if p.id == race.BUTTONS_SET][0]
        self.assertEqual(0x0E, w.payload[1 + 8 + 4])
        self.assertEqual(0x08, w.payload[1 + 4])


class CustomEqPayload(unittest.TestCase):
    def test_ui_data_layout(self):
        c = device.CustomEq([3, 0, -2, 1.5, 4])
        ui = c.ui_data()
        self.assertEqual(5 + 10 * 18, len(ui))
        at = 5
        self.assertEqual((1, 2), (ui[at], ui[at + 1]))
        self.assertEqual(6000, struct.unpack("<i", ui[at + 2:at + 6])[0])     # 60 Hz
        self.assertEqual(300, struct.unpack("<i", ui[at + 6:at + 10])[0])     # +3 dB
        self.assertEqual(91, struct.unpack("<i", ui[at + 14:at + 18])[0])     # Q 0.91
        self.assertEqual(0, ui[5 + 5 * 18])                                   # band 6 disabled
        ext = c.ui_ext()
        self.assertEqual(101, struct.unpack("<i", ext[:4])[0])

    def test_realtime_blocks(self):
        rt = device.CustomEq([0, 0, 0, 0, 0]).realtime()
        self.assertEqual(2, race.u16(rt, 0))       # 44.1 and 48 kHz
        self.assertEqual(1, race.u16(rt, 4))       # first block: rate id 1
        self.assertEqual(53, race.u16(rt, 6))      # 3 + 10*5 shorts

    def test_gain_range(self):
        with self.assertRaises(device.RailError):
            device.CustomEq([13, 0, 0, 0, 0])
        with self.assertRaises(device.RailError):
            device.CustomEq([0, 0, 0])


class Btsnoop(unittest.TestCase):
    def test_extracts_rfcomm_race_frames(self):
        frame = race.Packet.of(race.MMI_GET, 0, 0).bytes()
        rf = bytes((0x4B, 0xEF, (len(frame) << 1) | 1)) + frame + b"\x9a"   # RFCOMM UIH on DLCI 18
        l2 = struct.pack("<HH", len(rf), 0x0041) + rf
        acl = struct.pack("<HH", 0x0003 | (2 << 12), len(l2)) + l2
        rec = b"\x02" + acl
        hdr = b"btsnoop\x00" + struct.pack(">II", 1, 1002)
        data = hdr + struct.pack(">IIIIq", len(rec), len(rec), 0, 0, 1000) + rec
        with tempfile.NamedTemporaryFile(suffix=".log", delete=False) as f:
            f.write(data)
        try:
            out = btsnoop.extract(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(1, len(out))
        self.assertTrue(out[0].sent)
        self.assertEqual(race.MMI_GET, out[0].packet.id)
        self.assertIn("channel 9", out[0].channel)


if __name__ == "__main__":
    unittest.main()


class RealSessionLogic(unittest.TestCase):
    """RaceSession's send/receive/relay logic over a local socket pair standing in for RFCOMM."""

    def test_request_and_relay_over_a_socket(self):
        import socket
        import threading
        from railanc.transport import RaceSession

        a, b = socket.socketpair()
        sess = RaceSession("00:00:00:00:00:00", 1)
        a.setblocking(False)
        sess.sock = a

        def earbud():
            buf = race.Parser()
            n = 0
            while n < 2:
                for p in buf.feed(b.recv(4096)):
                    n += 1
                    if p.id == race.MMI_GET:
                        # an unrelated indication first, then the answer split in two pieces
                        b.send(race.Packet(0x0D00, b"\x05\x01", race.TYPE_INDICATION).bytes())
                        ans = race.Packet(race.MMI_GET, bytes((0, 0, 0, 2)), race.TYPE_RESPONSE).bytes()
                        b.send(ans[:3]); b.send(ans[3:])
                    elif p.id == race.RELAY:
                        inner = race.Packet(race.BATTERY, b"\x00\x01\x47", race.TYPE_RESPONSE)
                        b.send(race.Packet(race.RELAY, b"\x00", race.TYPE_RESPONSE).bytes())
                        b.send(race.Packet(race.RELAY, b"\x05\x01" + inner.bytes(), race.TYPE_INDICATION).bytes())

        t = threading.Thread(target=earbud)
        t.start()
        r = sess.request(race.mmi_get(0), timeout=2)
        self.assertEqual(2, r.data[0])
        q = sess.request_relayed(b"\x05\x01", race.Packet.of(race.BATTERY, 0), timeout=2)
        self.assertEqual((race.BATTERY, 0x47), (q.id, q.data[1]))
        t.join(2)
        a.close(); b.close()


class Sdp(unittest.TestCase):
    def test_parses_a_record_with_rfcomm_channel(self):
        import uuid
        from railanc import transport

        def de_uuid128(u):
            return b"\x1c" + u.bytes

        def seq(body):
            return bytes((0x35, len(body))) + body

        race_uuid = uuid.UUID("ffeeddcc-bbaa-9988-7766-554433221100")
        classes = seq(de_uuid128(race_uuid))
        pdl = seq(seq(b"\x19\x01\x00") + seq(b"\x19\x00\x03" + b"\x08\x0c"))   # L2CAP, RFCOMM ch 12
        name = b"\x25\x04RACE"
        rec = seq(b"\x09\x00\x01" + classes + b"\x09\x00\x04" + pdl + b"\x09\x01\x00" + name)
        records, _ = transport._de_parse(seq(rec))
        self.assertEqual(1, len(records))
        attrs = {records[0][i]: records[0][i + 1] for i in range(0, len(records[0]), 2)}
        self.assertEqual([race_uuid], attrs[1])
        self.assertEqual("RACE", attrs[0x100])
        self.assertEqual(12, attrs[4][1][1])


class StoredCustom(unittest.TestCase):
    def test_reselects_without_writing(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        rail.write_custom_eq(device.CustomEq([4, 2, 0, 1, 3]))
        rail.select_preset("music")
        n_writes = sum(p.id == race.NV_WRITE for p in sess.sent)
        self.assertTrue(rail.select_stored_custom([4, 2, 0, 1, 3]))
        self.assertEqual(n_writes, sum(p.id == race.NV_WRITE for p in sess.sent))
        self.assertEqual("custom", rail.read_eq()["mode"])
        self.assertFalse(rail.select_stored_custom([0, 0, 0, 0, 0]))


class BothEarbuds(unittest.TestCase):
    """Regression (2026-12-29): the left earbud had the custom EQ, the right one didn't and was louder, and
    every apply said 'already in place' because only the connected earbud was read."""

    CURVE = [-12.0] * 5
    PROFILE = {"eq": {"mode": "custom", "gains": CURVE}}

    def earbuds(self, agent, partner):
        from fake_earbuds import real_state_bud
        sess = FakeSession()
        sess.agent, sess.partner = real_state_bud(), real_state_bud()
        for bud, has in ((sess.agent, agent), (sess.partner, partner)):
            if has:
                c = device.CustomEq(self.CURVE)
                bud.nv[race.PEQ_UI_DATA], bud.nv[F260 + race.PEQ_CUSTOM_OFFSET] = c.ui_data(), c.realtime()
        return sess

    def apply(self, sess, **kw):
        from railanc import profile
        lines = []
        for b in (sess.agent, sess.partner):
            if b:
                b.log.clear()
        ok = profile.apply(device.RailAnc(sess), self.PROFILE, say=lines.append, **kw)
        return ok, lines, sum(p.id == race.NV_WRITE for p in sess.agent.log)

    def assert_both(self, sess):
        want = device.CustomEq(self.CURVE).realtime()
        for b in (sess.agent, sess.partner):
            self.assertEqual(want, b.nv[F260 + race.PEQ_CUSTOM_OFFSET])

    def test_either_earbud_wrong_is_repaired(self):
        for agent, partner in ((True, False), (False, True), (False, False)):
            sess = self.earbuds(agent, partner)
            ok, _, writes = self.apply(sess)
            self.assertTrue(ok)
            self.assertGreater(writes, 0)
            self.assert_both(sess)

    def test_wrong_coefficients_behind_right_bands_are_repaired(self):
        sess = self.earbuds(True, True)
        sess.partner.nv[F260 + race.PEQ_CUSTOM_OFFSET] = device.CustomEq([0.0] * 5).realtime()
        self.assertTrue(self.apply(sess)[0])
        self.assert_both(sess)

    def test_repairs_a_mismatch_hidden_by_a_preset(self):
        sess = self.earbuds(True, False)
        sess.agent.group = 1
        self.assertTrue(self.apply(sess)[0])
        self.assert_both(sess)
        self.assertEqual(4, sess.agent.group)

    def test_no_write_when_both_match_unless_forced(self):
        sess = self.earbuds(True, True)
        self.assertEqual(0, self.apply(sess)[2])
        self.assertGreater(self.apply(sess, force=True)[2], 0)
        self.assert_both(sess)

    def test_one_earbud_in_use_is_not_a_failure(self):
        sess = self.earbuds(True, True)
        sess.partner = None
        ok, lines, writes = self.apply(sess)
        self.assertEqual((True, 0), (ok, writes))
        self.assertIn("only one earbud", lines[-1])

    def test_unreadable_other_earbud_is_reported(self):
        sess = self.earbuds(True, True)
        sess.request_relayed = lambda *a, **k: None
        ok, lines, writes = self.apply(sess)
        self.assertEqual((False, 0), (ok, writes))
        self.assertIn("failed", lines[0])


class OneEarbudReset(unittest.TestCase):
    """Regression (2026-12-31): an earbud that had gone back to factory settings and was used alone got nothing at
    all, because the EQ needed both earbuds and its failure skipped the buttons."""

    def setUp(self):
        from railanc.cli import read_toml
        self.prof = read_toml(SPEC / "profiles" / "my-settings.toml")

    def apply(self, sess, **kw):
        from railanc import profile
        rep, lines = profile.Report(), []
        for b in (sess.agent, sess.partner):
            if b:
                b.log.clear()
        ok = profile.apply(device.RailAnc(sess), self.prof, say=lines.append, report=rep, **kw)
        return ok, rep, lines

    def earbuds(self, alone_side=None):
        from fake_earbuds import real_state_bud
        sess = FakeSession(partner=alone_side is None)
        sess.agent = real_state_bud()
        sess.agent.group = 1
        sess.agent.only_side = alone_side
        if sess.partner:
            sess.partner = real_state_bud()
        return sess

    def test_alone_gets_everything_and_is_named(self):
        for side, name, absent in ((1, "left", "right"), (2, "right", "left")):
            sess = self.earbuds(side)
            ok, rep, lines = self.apply(sess)
            self.assertTrue(ok, lines)
            self.assertEqual((True, name, absent, [name]), (rep.alone, rep.side, rep.absent, rep.reset))
            self.assertEqual(4, sess.agent.group)
            self.assertFalse([x for x in lines if "failed" in x or "both" in x], lines)
            ok, rep, _ = self.apply(sess)  # and it isn't called reset the next time
            self.assertEqual((True, []), (ok, rep.reset))

    def test_buttons_are_sent_when_the_eq_fails(self):
        sess = self.earbuds()
        ask = sess.request
        sess.request = lambda p, timeout=3.0: race.Packet(p.id, b"\x01", race.TYPE_RESPONSE) if p.id == race.PEQ_REALTIME else ask(p, timeout)
        ok, _, lines = self.apply(sess)
        self.assertFalse(ok)
        self.assertEqual(2, sum(p.id == race.BUTTONS_SET for p in sess.agent.log), lines)

    def test_known_buttons_are_left_alone_unless_something_was_wrong(self):
        sets = lambda: sum(p.id == race.BUTTONS_SET for p in sess.agent.log)
        sess = self.earbuds()
        self.assertEqual(["connected", "other"], self.apply(sess, buttons_known=True)[1].reset)
        self.assertEqual(2, sets())
        self.apply(sess, buttons_known=True)
        self.assertEqual(0, sets())
        self.apply(sess)
        self.assertEqual(2, sets())
        self.apply(sess, buttons_known=True, force=True)
        self.assertEqual(2, sets())
        from fake_earbuds import real_state_bud
        sess.partner = real_state_bud()
        self.assertEqual(["other"], self.apply(sess, buttons_known=True)[1].reset)
        self.assertEqual(2, sets())

    def test_both_sides_refused_is_a_failure(self):
        sess = self.earbuds(3)
        self.assertFalse(self.apply(sess)[0])

    def test_a_flat_curve_somebody_chose_is_not_a_reset(self):
        sess = self.earbuds()
        flat = device.CustomEq([0.0] * 5)
        for b in (sess.agent, sess.partner):
            b.nv[race.PEQ_UI_DATA] = flat.ui_data()
        self.assertEqual([], self.apply(sess)[1].reset)


class Watch(unittest.TestCase):
    def watch(self, events, alone=(), joined=True):
        """Run cmd_watch over made-up events; returns how often it applied."""
        import time
        import types
        from railanc import cli
        applied, alone = [], list(alone)

        def apply(args):
            applied.append(1)
            args.alone = alone.pop(0) if alone else False
            return 0

        def feed(address, interval):
            for e in events:
                if isinstance(e, float):
                    time.sleep(e)
                else:
                    yield e

        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.multiple(
                cli, STATE_DIR=Path(tmp), PAIRING_LOG=Path(tmp) / "p.log", SECOND_EARBUD_AFTER=(0.05, 0.1), JOIN_SETTLE=0, cmd_apply=apply,
                _connect_events=feed, resolve_target=lambda a: ("AA:BB:CC:DD:EE:FF", 18), is_connected=lambda a: True,
                bluez_state=lambda a: "", second_earbud_joined=lambda *a: joined), contextlib.redirect_stdout(io.StringIO()):
            cli.cmd_watch(types.SimpleNamespace(profile=tmp, interval=1, delay=0))
        return len(applied)

    def test_a_quick_reconnect_is_applied_but_a_repeated_signal_is_not(self):
        self.assertEqual(1, self.watch(["connected", "connected"]))
        self.assertEqual(2, self.watch(["connected", "disconnected", "connected"]))

    def test_the_second_earbud_gets_its_settings_when_it_joins(self):
        self.assertEqual(2, self.watch(["connected", 0.4], alone=[True]))
        self.assertEqual(1, self.watch(["connected", 0.4], alone=[True], joined=False))
        self.assertEqual(1, self.watch(["connected", "disconnected", 0.4], alone=[True]))


class PartnerJoins(unittest.TestCase):
    """The announcement as the real earbuds sent it (2026-12-31), through the real session code."""
    JOINED = bytes.fromhex("055D0800000D000005090305")

    def setUp(self):
        import socket
        from railanc.transport import RaceSession
        ours, self.buds = socket.socketpair()
        self.sess = RaceSession("", 18)
        self.sess.sock = ours
        self.addCleanup(self.buds.close)
        self.addCleanup(self.sess.close)
        self.rail = device.RailAnc(self.sess)

    def test_join_is_heard(self):
        self.buds.send(self.JOINED)
        self.assertTrue(self.rail.partner_joins(1))

    def test_other_messages_and_silence_are_not_a_join(self):
        self.buds.send(bytes.fromhex("055D03000100" "10") + bytes.fromhex("055D0600000D00000305"))
        self.assertFalse(self.rail.partner_joins(0.5))

    def test_it_stops_when_told(self):
        self.buds.send(self.JOINED)
        self.assertFalse(self.rail.partner_joins(1, stop=lambda: True))


class MemorySnapshot(unittest.TestCase):
    ADDRESS = bytes.fromhex("AABBCCDDEEFF")
    SECRET = bytes(range(0x30, 0x40))

    def setUp(self):
        from fake_earbuds import RailSim, real_state_bud, recording_session
        from railanc import memory
        self.memory = memory
        self.buds = real_state_bud(), real_state_bud()
        for b in self.buds:
            b.nv[0x3A01] = self.ADDRESS[::-1] + self.SECRET
        self.buds[1].nv[0x3A02] = b"\x07"
        self.sess = recording_session(RailSim(*self.buds))
        self.rail = device.RailAnc(self.sess)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "memory" / "entries.json"

    def test_the_search_finds_entries_goes_on_after_a_stop_and_never_writes(self):
        self.buds[0].nv[0x0005] = b"\x01"
        self.buds[0].nv[0x0011] = b"\x02"
        with unittest.mock.patch.object(self.memory, "LAST_KEY", 0x20):
            i = self.memory.Index.load(self.file)
            ask, left = self.sess.request, [0x10]

            def drops(p, timeout=3.0):
                left[0] -= 1
                if left[0] < 0:
                    raise OSError("gone")
                return ask(p, timeout)

            self.sess.request = drops
            with self.assertRaises(OSError):
                self.memory.search(self.rail, i)
            self.sess.request = ask
            i = self.memory.Index.load(self.file)
            self.assertEqual((0x10, [5]), (i.next, i.keys))
            self.memory.search(self.rail, i)
            self.assertEqual([5, 0x11], self.memory.Index.load(self.file).keys)
        self.assertEqual({race.NV_READ}, {p.id for p in self.buds[0].log})
        self.assertEqual(0o600, self.file.stat().st_mode & 0o777)

    def test_silence_is_not_taken_for_missing_entries(self):
        i = self.memory.Index(self.file)
        self.sess.request = lambda p, timeout=3.0: None
        with self.assertRaises(device.RailError):
            self.memory.search(self.rail, i)
        self.assertEqual(0, self.memory.Index.load(self.file).next)

    def test_the_report_shows_what_a_reset_changed_but_no_secrets(self):
        keys = [race.PEQ_UI_DATA, 0x3A01, 0x3A02]
        for b in self.buds:
            b.nv[race.PEQ_UI_DATA] = device.CustomEq([-12.0] * 5).ui_data()
        before = self.memory.take(self.rail, keys, "t1", "healthy")
        self.buds[1].nv[race.PEQ_UI_DATA] = device.FACTORY_EQ_UI
        del self.buds[1].nv[0x3A01]
        after = self.memory.take(self.rail, keys, "t2")
        after["buds"].reverse()  # the earbuds have swapped roles since
        self.assertEqual([(1, 0), (0, 1)], self.memory.match(before["buds"], after["buds"]))
        text = "\n".join(self.memory.report([before, after], b"salt", [self.ADDRESS]))
        self.assertIn("connected earbud: 2 entries, ON FACTORY SETTINGS", text)
        self.assertIn("other earbud: 2 entries, not on factory settings", text)
        self.assertIn("connected earbud now, compared with t1 healthy: 2 entries changed", text)
        self.assertIn("other earbud now, compared with t1 healthy: 0 entries changed", text)
        self.assertRegex(text, r"3A01: 22 bytes, #\w{8}, HOLDS THIS COMPUTER'S ADDRESS  ->  absent")
        for secret in (self.SECRET, self.ADDRESS, self.ADDRESS[::-1]):
            for form in (secret.hex(), secret.hex(" "), secret.hex(":")):
                self.assertNotIn(form.lower(), text.lower())

    def test_quiet_sessions_write_no_frames(self):
        import socket
        from railanc.transport import RaceSession
        ours, buds = socket.socketpair()
        self.addCleanup(buds.close)
        s = RaceSession("", 18)
        s.sock = ours
        self.addCleanup(s.close)
        s.quiet = True
        buds.send(race.Packet(race.NV_READ, race.le16(16) + self.SECRET, race.TYPE_RESPONSE).bytes())
        self.assertEqual(self.SECRET, s.request(race.nv_read(0x3A01)).data)
        self.assertEqual([], s.log_lines)


class PairingMemory(unittest.TestCase):
    """Reading what the earbuds remember must never write a pairing secret down."""

    def test_secrets_stay_out_of_the_logs(self):
        key, addr = bytes(range(0x40, 0x50)), bytes(range(0xA0, 0xA6))
        for cmd, body in ((race.LINK_KEYS, bytes((0, 1, 0)) + addr + key), (race.BD_ADDRESS, b"\x00\x00" + addr)):
            rsp = race.Packet(cmd, body, race.TYPE_RESPONSE)
            relayed = race.Packet(race.RELAY, b"\x05\x0B" + rsp.bytes(), race.TYPE_INDICATION)
            cut = race.Packet(race.RELAY, relayed.payload[:-3], race.TYPE_INDICATION)
            for p in (rsp, relayed, cut):
                for secret in (key, addr):
                    self.assertNotIn(race.hexs(secret[:3]), str(p))
        self.assertIn("05 5B", race.Packet(race.BATTERY, b"\x00", race.TYPE_RESPONSE).describe())

    def test_odd_answers_are_reported_not_raised(self):
        from railanc import pairing
        R = lambda b: race.Packet(race.LINK_KEYS, b, race.TYPE_RESPONSE)
        for p in (None, R(b""), R(b"\x00"), R(b"\xff"), R(b"\x00\x02\x00" + bytes(22)), R(b"\x00\xf0")):
            keys, note = pairing.parse_keys(p, b"s")
            self.assertIsNone(keys)
            self.assertTrue(note)
        self.assertEqual(([], ""), pairing.parse_keys(R(b"\x00\x00\x00"), b"s"))

    def test_bluez_lines_lose_their_addresses(self):
        from railanc import cli
        out = cli.hide_addresses("dev_AA_BB_CC_DD_EE_FF AA:BB:CC:DD:EE:FF 11:22:33:44:55:66", b"s")
        self.assertNotIn("BB", out)
        a, b, c = out.replace("dev_", "").split()
        self.assertEqual(a, b)
        self.assertNotEqual(b, c)


class OpenOnce(unittest.TestCase):
    """Regression (first hardware run, 2026-12-12): open_session opened RFCOMM, then 'with' opened it
    a second time, and the earbuds answered EBUSY."""

    def test_cli_path_opens_the_channel_once(self):
        import socket
        import types
        from railanc import cli, transport

        opens = []

        def fake_open(self):
            if opens:
                raise transport.BtError("could not open RFCOMM channel: [Errno 16] Device or resource busy")
            a, b = socket.socketpair()
            a.setblocking(False)
            self.sock, self._peer = a, b
            opens.append(1)

        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(transport.RaceSession, "open", fake_open), \
                unittest.mock.patch.object(cli, "STATE_DIR", Path(tmp)), \
                unittest.mock.patch.object(cli, "resolve_target", lambda args: ("AA:BB:CC:DD:EE:FF", 18)):
            args = types.SimpleNamespace(cmd="status", verbose=False, channel=None)
            sess, _ = cli.open_session(args)
            with sess:
                self.assertIsNotNone(sess.sock)
            sess._peer.close()
            sess.close()
        self.assertEqual(1, len(opens))

    def test_prefers_the_skullcandy_channel(self):
        import uuid
        from railanc import transport
        # the services the real Rail ANC advertised on the first hardware run
        svcs = [transport.Service("Headset-HS", [0x1108], 1),
                transport.Service("SerialPort", [uuid.UUID("00000000-0000-0000-0099-aabbccddeeff")], 3),
                transport.Service("Skullcandy", [uuid.UUID("ffeeddcc-bbaa-9988-7766-554433221100")], 18),
                transport.Service("Skullcandy_Audio", [uuid.UUID("351178d6-76dd-4ec3-b939-43f9a11e3617")], 19)]
        self.assertEqual(18, transport.pick_race_channel(svcs))
        self.assertEqual(3, transport.pick_race_channel(svcs[:2]))


class SharedConversations(unittest.TestCase):
    """spec/vectors/conversations: real and simulated conversations, replayed through the real RaceSession.
    railanc must send the same frames in the same order and read the same values (the Android tests do the same)."""

    def replay(self, name):
        from railanc.transport import RaceSession

        script = []  # (tx packet, [rx packets])
        for line in (SPEC / "vectors" / "conversations" / name).read_text().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            kind, rest = line.split(" ", 1)
            pkt = race.Packet.parse_hex(rest.split("] ", 1)[1])
            if kind == "TX":
                script.append((pkt, []))
            else:
                script[-1][1].append(pkt)
        test = self

        class ReplaySession(RaceSession):
            def __init__(self):
                super().__init__("88:08:94:00:00:00", 18)
                self.sock = object()
                self.i = 0

            def send(self, p):
                test.assertLess(self.i, len(script), f"{name}: sent more frames than the conversation has")
                want, answers = script[self.i]
                test.assertEqual(race.hexs(want.bytes()), race.hexs(p.bytes()), f"{name}: frame {self.i}")
                self.i += 1
                self.pending.extend(answers)

            def _pump(self, timeout):
                pass

            def close(self):
                self.sock = None

        return ReplaySession(), script

    def check(self, name, got, want):
        for k, v in want.items():
            self.assertIn(k, got, f"{name}: {k}")
            if isinstance(v, list):
                self.assertEqual(len(v), len(got[k]), f"{name}: {k}")
                for x, y in zip(v, got[k]):
                    self.assertAlmostEqual(x, y, 2, f"{name}: {k}")
            else:
                self.assertEqual(v, got[k], f"{name}: {k}")

    def test_every_conversation(self):
        from railanc import profile
        from railanc.cli import read_toml

        index = json.loads((SPEC / "vectors" / "conversations" / "index.json").read_text())
        for c in index["conversations"]:
            sess, script = self.replay(c["file"])
            rail = device.RailAnc(sess)
            with tempfile.TemporaryDirectory() as tmp:
                for st in c["steps"]:
                    want = st.get("expect", {})
                    do = st["do"]
                    if do == "status":
                        s = rail.status()
                        got = {"chip": s.chip, "battery": s.battery, "anc_mode": s.anc_mode, "anc_raw": s.anc_raw,
                               "level_db": s.level_db, "eq_mode": s.eq.get("mode"), "eq_gains": s.eq.get("gains"),
                               "eq_group": s.eq.get("group"), "eq_groups": s.eq.get("groups")}
                    elif do == "pairing":
                        from railanc import pairing
                        m = pairing.read_memory(rail, b"test")
                        got = {"verdict": m.verdict(), "firmware": m.connected.firmware,
                               "connected_keys": " ".join(m.connected.keys), "other_keys": " ".join(m.other.keys)}
                    elif do == "read_eq":
                        e = rail.read_eq()
                        got = {"eq_mode": e.get("mode"), "eq_gains": e.get("gains")}
                    elif do == "preset":
                        rail.select_preset(st["name"])
                        got = {}
                    elif do == "buttons":
                        got = {"written": rail.set_buttons(st["side"], st["set"])}
                    elif do == "noise":
                        try:
                            rail.set_noise(st["mode"])
                            got = {"ok": True}
                        except device.RailError:
                            got = {"ok": False}
                    elif do == "apply":
                        prof = read_toml(SPEC / "profiles" / st["profile"])
                        rep = profile.Report()
                        got = {"ok": profile.apply(rail, prof, Path(tmp), say=lambda s: None, force=st.get("force", False),
                                                   buttons_known=st.get("buttons_known", False), report=rep),
                               "side": rep.side, "reset": " ".join(rep.reset)}
                    else:
                        self.fail(f"unknown step {do}")
                    self.check(c["file"], got, want)
            self.assertEqual(len(script), sess.i, f"{c['file']}: frames left unsent")

    def test_vectors_are_up_to_date(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "make_vectors.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)


class Profiles(unittest.TestCase):
    def test_shared_profiles_are_valid(self):
        from railanc import profile
        from railanc.cli import read_toml
        for f in sorted((SPEC / "profiles").glob("*.toml")):
            self.assertEqual([], profile.check(read_toml(f)), f.name)

    def test_problems_are_explained(self):
        from railanc import profile
        p = profile.check({"eq": {"mode": "custom", "gains": [0, 0, 0]}, "noise": {"mode": "loud"},
                           "buttons": {"left_wiggle": "play_pause", "right_single": "dance"}})
        self.assertEqual(4, len(p))


class SecondHardwareRun(unittest.TestCase):
    """Behaviour seen on the real Rail ANC in the second hardware run (2026-12-12)."""

    def test_buttons_written_whole_when_the_map_is_not_reported(self):
        sess = FakeSession()
        sess.agent.report_buttons = False
        rail = device.RailAnc(sess)
        full = rail.set_buttons("left", {"single": "volume_down", "double": "play_pause", "hold": "track_back"})
        self.assertEqual({"single": "volume_down", "double": "play_pause", "triple": "stay_aware", "hold": "track_back"}, full)
        w = [p for p in sess.sent if p.id == race.BUTTONS_SET][-1]
        # side 1; single 0B (vol down), double 60 (play/pause, state 0E), triple 94, hold 5B (previous)
        self.assertEqual("05 5A 23 00 03 00 01 "
                         "00 00 0B 00 08 00 00 00 "
                         "05 00 60 00 0E 00 00 00 "
                         "06 00 94 00 08 00 00 00 "
                         "02 00 5B 00 08 00 00 00", race.hexs(w.bytes()))
        self.assertEqual({"single": "volume_down", "double": "play_pause", "triple": "stay_aware", "hold": "track_back"},
                         device.button_names(sess.agent.buttons[1]))

    def test_stay_aware_needs_the_learned_values(self):
        sess = FakeSession()
        rail = device.RailAnc(sess)
        with self.assertRaises(device.RailError):
            rail.set_noise("aware")  # PairFree's (4, 4): refused, as on the real earbuds
        rail.aware_filter, rail.aware_type = 9, 0
        rail.set_noise("aware")
        self.assertEqual(("aware", 9), rail.anc_state())
        self.assertEqual(bytes((9, 0, 0)), rail.anc_raw())
