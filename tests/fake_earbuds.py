"""A simulated pair of Airoha earbuds for testing the conversations without hardware.

It models what the SDK's code expects the firmware to do (NV key store per earbud, the
running PEQ group, relay to the partner, ANC state). It is a model, not the firmware:
passing these tests proves the conversation is self-consistent, not that the real
earbuds accept it.
"""

from __future__ import annotations

import struct

from railanc import race

F260 = race.PEQ_COEF_BASE


def subset(keys):
    out = race.le16(len(keys))
    for k in keys:
        out += race.le16(1) + race.le16(0) + race.le16(k)
    return out


class Bud:
    def __init__(self, chip="AB1562E"):
        self.nv = {
            race.NV_CHIP_NAME: chip.encode() + b"\x00",
            # audio path: a count, then entries of <path type u16> <subset key u16>; type 0 names the subset
            race.PEQ_AUDIO_PATH: race.le16(1) + race.le16(0) + race.le16(0xF234),
            # factory presets: music, bass, podcast
            0xF234: subset([F260, F260 + 1, F260 + 2]),
        }
        self.group = 1
        self.anc = 0
        self.anc_type = 0
        self.report_buttons = True  # the real Rail ANC answers the button read with status only
        self.gain = bytes.fromhex("D4FEC800000000000000")  # what the real earbuds answered
        self.followup = None
        self.battery = 80
        self.buttons = {1: [(0, 0, 0x60), (5, 0, 0x5A), (6, 0, 0x94), (2, 0, 0xBE)],
                        2: [(0, 0, 0x60), (5, 0, 0x5A), (6, 0, 0x94), (2, 0, 0xBE)]}
        self.log = []

    def handle(self, p: race.Packet) -> race.Packet | None:
        self.log.append(p)
        R = lambda payload: race.Packet(p.id, bytes(payload), race.TYPE_RESPONSE)
        d = p.payload
        if p.id == race.NV_READ:
            key = race.u16(d, 0)
            val = self.nv.get(key, b"")
            return R(race.le16(len(val)) + val)
        if p.id == race.NV_WRITE:
            self.nv[race.u16(d, 0)] = bytes(d[2:])
            return R(b"\x00")
        if p.id == race.MMI_GET:
            mod = race.u16(d, 0)
            if mod == 0:
                return R(bytes((0, 0, 0, self.group)))
            if mod == 5:
                return R(bytes((5, 0, 0, self.anc, self.anc_type, 0)))
        if p.id == race.MMI_SET:
            records = len(self._records())
            if not 1 <= d[2] <= records:
                return R(bytes((0, 0, 1)))
            self.group = d[2]
            return R(bytes((0, 0, 0)))
        if p.id == race.ANC:
            if d[1] == race.ANC_ON:
                if (d[2], d[3]) == (4, 4):  # the real Rail ANC refuses PairFree's Stay-Aware values
                    return race.Packet(p.id, b"\xff" + bytes(d[1:]) + b"\x00", race.TYPE_RESPONSE)
                self.anc, self.anc_type = d[2], d[3]
                return R(b"\x00")
            if d[1] == race.ANC_OFF:
                self.anc = 0
                return R(b"\x00")
            if d[1] == race.ANC_GAIN_READ:
                return R(b"\x00\x0D" + self.gain)
            if d[1] == race.ANC_GAIN_WRITE:
                self.gain = bytes(d[2:10]) + bytes(2)
                return R(b"\x00")
        if p.id in (race.PEQ_REALTIME, race.PEQ_SAVE_STATUS, race.PEQ_SYNC_UI):
            return R(b"\x00")
        if p.id == race.BATTERY:
            self.followup = race.Packet(p.id, bytes((0, 0, self.battery)), race.TYPE_INDICATION)
            return R(b"\x00")
        if p.id == race.CASE_BATTERY:
            return R(bytes((0, 55)))
        if p.id == race.BUTTONS_GET:
            out = b""
            for t, k, ev in self.buttons[d[0]]:
                out += bytes((t, k, ev & 0xFF, ev >> 8, 8, 0, 0, 0))
            self.followup = race.Packet(p.id, b"\x00" + out, race.TYPE_INDICATION) if self.report_buttons else None
            return R(b"\x00")
        if p.id == race.BUTTONS_SET:
            side = d[0]
            ents = []
            for at in range(1, len(d), 8):
                ents.append((d[at], d[at + 1], d[at + 2] | (d[at + 3] << 8)))
            self.buttons[side] = ents
            return race.Packet(race.BUTTONS_SET, b"\x00", race.TYPE_RESPONSE)
        return R(b"\x01")

    def _records(self):
        s = self.nv[0xF234]
        return [None] * race.u16(s, 0)


class FakeSession:
    """Stands in for RaceSession: the connected bud answers directly, the partner through the relay."""

    def __init__(self, partner=True):
        self.agent = Bud()
        self.partner = Bud() if partner else None
        self.sent = []

    def send(self, p):
        self.sent.append(p)
        if p.id == race.RELAY:
            inner = race.Parser().feed(p.payload[2:])[0]
            if self.partner:
                self.partner.handle(inner)
        else:
            self.agent.handle(p)

    def request(self, p, timeout=3.0):
        self.sent.append(p)
        if p.id == race.RELAY_DST:
            if self.partner is None:
                return race.Packet(p.id, b"", race.TYPE_RESPONSE)
            return race.Packet(p.id, bytes((5, 0x01)), race.TYPE_RESPONSE)
        return self.agent.handle(p)

    def request_indication(self, p, timeout=1.5):
        self.agent.followup = None
        rsp = self.request(p)
        ind, self.agent.followup = self.agent.followup, None
        return rsp, ind

    def request_relayed(self, dst, inner, timeout=4.0, indication=False):
        self.sent.append(race.relay(dst, inner))
        if self.partner is None:
            return None
        self.partner.followup = None
        ans = self.partner.handle(inner)
        if indication:
            ans, self.partner.followup = self.partner.followup, None
            if ans is None:
                return None
        wrapped = race.Packet(race.RELAY, dst + ans.bytes(), race.TYPE_INDICATION)
        return race.unwrap_relay(wrapped)

    def drain(self, seconds=0.3):
        return []
