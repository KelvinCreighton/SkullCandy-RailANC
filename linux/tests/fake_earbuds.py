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
        self.gain = bytes.fromhex("D4FEC8000000000000000000")  # what the real earbuds answered
        self.written = set()  # sides whose map was written since the last reset
        self.followup = None
        self.battery = 80
        self.case = 55
        self.buttons = {1: [(0, 0, 0x60), (5, 0, 0x5A), (6, 0, 0x94), (2, 0, 0xBE)],
                        2: [(0, 0, 0x60), (5, 0, 0x5A), (6, 0, 0x94), (2, 0, 0xBE)]}
        self.only_side = None  # 1 left, 2 right: this earbud is used alone
        self.log = []
        self.address = bytes(range(1, 7))
        self.link_keys = [bytes([0x11] * 16), bytes([0x22] * 16)]  # made up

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
        if p.id == race.BD_ADDRESS:
            return R(b"\x00\x00" + self.address)
        if p.id == race.BUILD_VERSION:
            return R(b"\x00SIM_V1.0.1")
        if p.id == race.LINK_KEYS:
            return R(bytes((0, len(self.link_keys), 0)) + b"\x00".join(bytes(6) + k for k in self.link_keys))
        if p.id == race.CASE_BATTERY:
            return R(bytes((self.case,)) if self.case == 0xFF else bytes((0, self.case)))  # FF: case not reporting
        if p.id == race.BUTTONS_GET:
            out = b""
            for t, k, ev in self.buttons[d[0]]:
                out += bytes((t, k, ev & 0xFF, ev >> 8, 8, 0, 0, 0))
            if d[0] in self.written:  # once written, the real ones put the map in the response (2026-12-13)
                return R(b"\x00" + out)
            self.followup = race.Packet(p.id, b"\x00" + out, race.TYPE_INDICATION) if self.report_buttons else None
            return R(b"\x00")
        if p.id == race.BUTTONS_SET:
            side = d[0]
            if self.only_side and side != self.only_side:  # alone, asked for the other side
                return race.Packet(race.BUTTONS_SET, b"\xfe", race.TYPE_RESPONSE)
            ents = []
            for at in range(1, len(d), 8):
                ents.append((d[at], d[at + 1], d[at + 2] | (d[at + 3] << 8)))
            self.buttons[side] = ents
            if not self.report_buttons:
                self.written.add(side)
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
        self.agent.followup = None
        return self.agent.handle(p)

    def wait_for(self, match, timeout=3.0):
        ind, self.agent.followup = self.agent.followup, None
        return ind if ind is not None and match(ind) else None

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


# ---------------------------------------------------------------------------------------------
# Byte-level simulation: answers frames the way the real Rail ANC does (status-only responses
# followed by indications, relayed answers wrapped in 0D01 indications), so the real RaceSession
# can be driven through it and the whole conversation written down as a transcript.

# What the real earbuds held after the Skullcandy app had stored its flat custom curve
# (hardware, 2026-12-12; spec/vectors/conversations/hw-status.txt).
def real_state_bud():
    """A Bud holding what the real earbuds held: 3 presets + the app's flat custom curve, running it."""
    from railanc import device
    b = Bud()
    b.nv[race.NV_CHIP_NAME] = b"AB1562E"
    flat = device.CustomEq([0.0] * 5)
    b.nv[race.PEQ_AUDIO_PATH] = bytes.fromhex("01000000" "34F2")
    b.nv[0xF234] = bytes.fromhex("0400" "0200" "000060F2" "01007AF2" "0200" "000061F2" "01007AF2"
                                 "0100" "000062F2" "0100" "00007CF2")
    # our ui_data() writes zeros for the unused bands 6-10, the real earbuds hold defaults there
    b.nv[race.PEQ_UI_DATA] = device.FACTORY_EQ_UI
    b.nv[race.PEQ_UI_EXT] = flat.ui_ext()
    b.nv[race.PEQ_UI_PEAK] = bytes(8)
    b.nv[F260 + race.PEQ_CUSTOM_OFFSET] = flat.realtime()
    b.group = 4
    b.anc = 3
    b.battery = 0x5F
    b.case = 0xFF
    b.report_buttons = False
    return b


class RailSim:
    """Two Buds behind one connection; answer(tx) gives the frames the connected bud sends back."""

    PARTNER = bytes((0x05, 0x0B))

    def __init__(self, agent: Bud, partner: Bud | None, greeting: bool = True):
        self.agent, self.partner = agent, partner
        # the real earbuds announce their voice-control state right after the channel opens
        self.greeting = race.Packet(0x0001, bytes((0x10,)), race.TYPE_INDICATION) if greeting else None

    @staticmethod
    def _answers(bud: Bud, p: race.Packet) -> list:
        bud.followup = None
        if p.id == race.PEQ_SYNC_UI:  # the real earbuds send nothing back (hardware log, 2026-12-12)
            bud.log.append(p)
            return []
        rsp = bud.handle(p)
        out = [rsp] if rsp is not None else []
        if bud.followup is not None:
            out.append(bud.followup)
            bud.followup = None
        return out

    def answer(self, p: race.Packet) -> list:
        if self.greeting is not None:
            g, self.greeting = self.greeting, None
            return [g] + self.answer(p)
        if p.id == race.RELAY_DST:
            payload = bytes((0, 0)) + self.PARTNER + bytes((3, 5)) if self.partner else bytes((0, 0, 3, 5))
            return [race.Packet(p.id, payload, race.TYPE_RESPONSE)]
        if p.id == race.RELAY:
            if self.partner is None:
                return [race.Packet(race.RELAY, b"\x01", race.TYPE_RESPONSE)]
            inner = race.Parser().feed(p.payload[2:])[0]
            out = [race.Packet(race.RELAY, b"\x00", race.TYPE_RESPONSE)]
            for a in self._answers(self.partner, inner):
                out.append(race.Packet(race.RELAY, p.payload[:2] + a.bytes(), race.TYPE_INDICATION))
            return out
        return self._answers(self.agent, p)


def recording_session(sim: RailSim):
    """A real RaceSession whose 'socket' is the simulation; .lines is the transcript (TX/RX lines)."""
    from railanc.transport import RaceSession

    class Recording(RaceSession):
        def __init__(self):
            super().__init__("00:00:00:00:00:00", 18)
            self.sock = object()
            self.lines = []

        def send(self, p):
            self.lines.append(f"TX {p.describe(hide=False)}")
            for a in sim.answer(p):
                self.lines.append(f"RX {a.describe(hide=False)}")
                self.pending.append(a)

        def _pump(self, timeout):
            pass

        def close(self):
            self.sock = None

    return Recording()
