"""What the Skullcandy app does with the Rail ANC, as RACE conversations.

Sources: PairFree's static analysis of the Skullcandy app (docs/skullcandy/PROTOCOL.md
sections 13, 14, 16) and its Kotlin implementation (JblAirohaEq, SkullcandyRaceTalk,
RailButtons, SkullcandyGain), GPL-3.0. Nothing here was tested on real earbuds by
PairFree; see docs/PROTOCOL.md for the verification status of each command.
"""

from __future__ import annotations

import json
import math
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import peq, race
from .transport import BtError, RaceSession

# ------------------------------------------------------------------ Rail ANC facts (from the app)

EQ_PRESETS = {"music": 1, "bass": 2, "podcast": 3}  # SKDYEqualizerModeUtils for railANC
EQ_PRESET_NAMES = {1: "music", 2: "bass", 3: "podcast"}
EQ_CUSTOM_CATEGORY = 101
EQ_BANDS_HZ = (60, 250, 1000, 4000, 12000)
EQ_Q = 0.91
EQ_RANGE_DB = 12

ANC_RANGE = (-20.0, 0.0)          # dB, noise cancelling strength
AWARE_RANGE = (-90.0, 6.0)        # dB, Stay-Aware (transparency) strength
ANC_FILTER, ANC_TYPE = 3, 0       # hybrid ANC
AWARE_FILTER, AWARE_TYPE = 4, 4   # transparency

# The out-of-the-box touch controls (Rail ANC quick start guide)
BUTTON_DEFAULTS = {"single": "play_pause", "double": "track_forward", "triple": "stay_aware", "hold": "spotify"}
BUTTON_SIDES = {"left": 1, "right": 2}
BUTTON_GESTURES = {"single": 0x00, "double": 0x05, "triple": 0x06, "hold": 0x02}
BUTTON_ACTIONS = {
    "play_pause": 0x60, "stay_aware": 0x94, "track_forward": 0x5A, "track_back": 0x5B,
    "volume_up": 0x0A, "volume_down": 0x0B, "spotify": 0xBE, "take_photo": 0xC0,
    "voice_assistant": 0x33, "none": 0x00,
}


class RailError(Exception):
    """status: what the earbuds answered when they refused something, if they did."""

    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


# What an earbud answers when asked to set the buttons of the side that isn't in use (seen 2026-12-12 to 12-31).
STATUS_ABSENT = 0xFE

# The custom curve (EF00) of an earbud that has gone back to factory settings: flat. Byte for byte the same in every
# such case seen on the real earbuds (2026-12-23, 12-28, 12-30, 12-31); they also run Music and hold no button map.
# railanc writes zeros for the unused bands and the Skullcandy app rounds differently, so it isn't mistaken for a
# flat curve somebody chose.
FACTORY_EQ_UI = bytes.fromhex(
    "000000000001027017000000000000C11900005B0000000102A861000000000000516B00005B0000000102A08601000000000042AD01005B00000001"
    "02801A06000000000008B506005B0000000102804F120000000000191F14005B0000000002A08601000000000050C30000C80000000002400D030000"
    "000000A0860100C80000000002801A060000000000400D0300C8000000000200350C0000000000801A0600C80000000002006A18000000000000350C00C8000000")


# ------------------------------------------------------------------ chip family

def chip_family(name: str) -> str:
    n = name.upper()
    if "AB1562" in n or "AB1563" in n:
        return "AB1562"
    if "AB1565_DUAL_CHIP" in n or "AB1568_DUAL_CHIP" in n:
        return "AB1568"
    if n.startswith(("AB158", "AB157", "MT283")):
        return "AB158X"
    if "AB1565" in n or "AB1568" in n or n.startswith("MT"):
        return "AB1568"
    return "AB155X"


# ------------------------------------------------------------------ Java float emulation

def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def f32_str_double(x: float) -> float:
    """Float.toString(x).toDouble(): the shortest decimal that names the float."""
    v = f32(x)
    if math.isnan(v) or math.isinf(v):
        return v
    for p in range(1, 10):
        s = float(f"{v:.{p}g}")
        if f32(s) == v:
            return s
    return v


def java_round_f(v: float) -> int:
    if math.isnan(v):
        return 0
    return int(math.floor(f32(f32(v) + f32(0.5))))


# ------------------------------------------------------------------ custom EQ payloads

@dataclass
class CustomEq:
    """The custom curve as the app builds it: 5 peak bands at Q 0.91, written at 44.1 and 48 kHz."""

    gains: list[float]
    master_db: float = 0.0
    chip: str = "AB1562"

    def __post_init__(self):
        if len(self.gains) != len(EQ_BANDS_HZ):
            raise RailError(f"custom EQ needs {len(EQ_BANDS_HZ)} gains ({', '.join(_hz(h) for h in EQ_BANDS_HZ)})")
        for g in self.gains:
            if not -EQ_RANGE_DB <= g <= EQ_RANGE_DB:
                raise RailError(f"gain {g} is outside -{EQ_RANGE_DB}..+{EQ_RANGE_DB} dB")
        q = f32(EQ_Q)
        self._ui = []  # (enable, hz, gain, bw, q) as float32
        for i in range(10):
            if i < len(self.gains):
                hz = f32(EQ_BANDS_HZ[i])
                bw = f32(hz / q)
                self._ui.append((True, hz, f32(self.gains[i]), bw, f32(hz / bw)))
            else:
                self._ui.append((False, 0.0, 0.0, 0.0, float("nan")))
        self.master_f = f32(self.master_db)

    def bands(self) -> list[peq.Band]:
        return [peq.Band(f32_str_double(hz), f32_str_double(g), f32_str_double(qq))
                for en, hz, g, bw, qq in self._ui if en]

    def rates(self) -> list[tuple[int, float]]:
        all_rates = [(1, 44100.0), (2, 48000.0), (5, 88200.0), (6, 96000.0)]
        return all_rates if self.chip == "AB158X" else all_rates[:2]

    def coef_blocks(self) -> list[bytes]:
        blocks = []
        for rid, fs in self.rates():
            r = peq.coefficients(fs, self.bands(), float(self.master_f), peq.Library.SERIALIZE)
            if r.shorts is None:
                raise RailError(f"the EQ library refuses this curve (code {r.code})")
            b = race.le16(rid) + race.le16(len(r.shorts))
            b += b"".join(struct.pack("<h", s) for s in r.shorts)
            blocks.append(b)
        return blocks

    def realtime(self) -> bytes:
        blocks = self.coef_blocks()
        return race.le16(len(blocks)) + b"\x00\x00" + b"".join(blocks)

    def ui_data(self) -> bytes:
        out = bytearray([0, 0, 0, 0, 0])  # rescale flag 0 and value 0, as the Skullcandy app stored them (hardware, 2026-12-12)
        for en, hz, g, bw, qq in self._ui:
            out += bytes((1 if en else 0, 2))
            for v in (hz, g, bw, qq):
                out += race.le32(java_round_f(f32(v * f32(100.0))) if not math.isnan(v) else 0)
        return bytes(out)

    def ui_ext(self) -> bytes:
        # the app stored 44100 in the rate field (hardware, 2026-12-12)
        return (race.le32(EQ_CUSTOM_CATEGORY) + race.le32(0) + race.le32(44100)
                + race.le16(len(self.gains)) + race.le32(int(float(self.master_f) * 100.0)))

    def peak100(self) -> int:
        return int(peq.peak_db(self.bands(), float(self.master_f), peq.Library.SERIALIZE) * 100.0)


def _hz(h: int) -> str:
    return f"{h // 1000}k" if h >= 1000 else str(h)


# ------------------------------------------------------------------ PEQ subset bookkeeping

@dataclass
class PeqRecord:
    coef_key: int
    custom: bool
    offset: int
    category: int


@dataclass
class PeqPath:
    audio_path: bytes
    subset_key: int
    subset: bytes
    records: list[PeqRecord]


def parse_records(subset: bytes, coef_base: int) -> list[PeqRecord]:
    if len(subset) < 2:
        return []
    count = race.u16(subset, 0)
    at = 2
    out = []
    for _ in range(count):
        if at + 5 >= len(subset):
            break
        n = race.u16(subset, at)
        key = race.u16(subset, at + 4)
        c = key - coef_base - race.PEQ_CUSTOM_OFFSET
        if 0 <= c <= 3:
            out.append(PeqRecord(key, True, c, c + EQ_CUSTOM_CATEGORY))
        else:
            out.append(PeqRecord(key, False, 0, len(out) + 1))
        at += n * 4 + 2
    return out


def updated_subset(subset: bytes, coef_key: int) -> bytes:
    if race.le16(coef_key).hex() in subset.hex():
        return subset
    n = race.u16(subset, 0) + 1
    return race.le16(n) + subset[2:] + bytes((1, 0, 0, 0)) + race.le16(coef_key)


# ------------------------------------------------------------------ the earbuds

@dataclass
class Status:
    chip: str = ""
    family: str = ""
    battery: dict = field(default_factory=dict)
    anc_mode: str | None = None
    anc_raw: int | None = None
    level: int | None = None
    level_db: float | None = None
    eq: dict = field(default_factory=dict)
    buttons: dict = field(default_factory=dict)


class RailAnc:
    def __init__(self, session: RaceSession):
        self.s = session
        self.chip_name: str | None = None
        self.family: str | None = None
        self.nvdm_version: int | None = None
        self.partner: bytes | None = None
        self._partner_checked = False
        self.alone = False  # True once the connected earbud has said that no other earbud is there
        self.factory = {False: False, True: False}  # by relayed: was that earbud on factory settings when last checked?
        # Stay-Aware's filter and type. PairFree's (4, 4) was refused by the real earbuds (status FF,
        # 2026-12-12); 'railanc learn-aware' reads the right values from the earbuds and saves them.
        self.aware_filter, self.aware_type = AWARE_FILTER, AWARE_TYPE

    # ---- basics

    def _ok(self, p: race.Packet | None, what: str) -> race.Packet:
        if p is None:
            raise RailError(f"no answer from the earbuds to {what}")
        if p.status not in (0, -1):
            raise RailError(f"the earbuds refused {what} (status {p.status})", p.status)
        return p

    def nv_read(self, key: int, length: int = race.PEQ_READ_LENGTH, relayed: bool = False) -> bytes:
        q = race.nv_read(key, length)
        if relayed:
            p = self.s.request_relayed(self._need_partner(), q)
        else:
            p = self.s.request(q)
        if p is None:
            raise RailError(f"no answer reading NV key {key:04X}")
        return p.data

    def read_chip(self) -> str:
        if self.chip_name is None:
            text = self.nv_read(race.NV_CHIP_NAME).rstrip(b"\x00").decode("ascii", "replace").strip()
            if len(text) < 4:
                raise RailError(f"unexpected chip name answer {text!r}")
            self.chip_name = text
            self.family = chip_family(text)
            if self.family == "AB1568":
                d = self.nv_read(race.NV_NVDM_VERSION)
                self.nvdm_version = d[0] if d else 0
        return self.chip_name

    @property
    def v3(self) -> bool:
        return self.family == "AB158X" or (self.family == "AB1568" and (self.nvdm_version or 0) > 1)

    @property
    def keys(self) -> tuple[int, int, int]:
        """(audio path key, group base, coefficient base) for this chip."""
        if self.v3:
            return race.PEQ_AUDIO_PATH_V3, race.PEQ_GROUP_BASE_V3, race.PEQ_COEF_BASE_V3
        return race.PEQ_AUDIO_PATH, race.PEQ_GROUP_BASE, race.PEQ_COEF_BASE

    def read_partner(self) -> bytes | None:
        if not self._partner_checked:
            self._partner_checked = True
            p = self.s.request(race.Packet(race.RELAY_DST))
            if p is not None:
                self.partner = self._partner_in(p)
                self.alone = self.partner is None
        return self.partner

    @staticmethod
    def _partner_in(p: race.Packet) -> bytes | None:
        d = p.payload
        return next((d[i:i + 2] for i in range(0, len(d) - 1, 2) if d[i] == race.PEQ_PARTNER_DST), None)

    def partner_joins(self, seconds: float, stop=lambda: False) -> bool:
        """Listen until the connected earbud announces that the other one has joined it (seen 2026-12-31)."""
        def joined(p: race.Packet) -> bool:
            return p.type == race.TYPE_INDICATION and p.id == race.RELAY_DST and self._partner_in(p) is not None

        for _ in range(max(1, round(seconds / 0.25))):
            if stop():
                return False
            if self.s.wait_for(joined, 0.25):
                self._partner_checked = self.alone = False  # ask again who is there
                return True
        return False

    def _need_partner(self) -> bytes:
        dst = self.read_partner()
        if dst is None:
            raise RailError("could not reach the second earbud: take both earbuds out of the case and try again")
        return dst

    # ---- status

    def battery(self) -> dict:
        """Levels in %. On the Rail ANC the 0CD6 response is status-only; the level follows as an
        indication 05 5D .. D6 0C 00 <role> <level> (hardware, 2026-12-12)."""
        out = {}
        rsp, ind = self.s.request_indication(race.Packet.of(race.BATTERY, 0))
        for p in (ind, rsp):
            if p and p.status == 0 and len(p.data) >= 2 and 0 <= p.data[1] <= 100:
                out["connected_bud"] = p.data[1]
                break
        if self.read_partner():
            q = self.s.request_relayed(self.partner, race.Packet.of(race.BATTERY, 0), indication=True)
            if q and q.status == 0 and len(q.data) >= 2 and 0 <= q.data[1] <= 100:
                out["other_bud"] = q.data[1]
        c = self.s.request(race.Packet(race.CASE_BATTERY))
        if c and c.status == 0 and c.data and 1 <= c.data[0] <= 100:  # FF = case not reporting
            out["case"] = c.data[0]
        return out

    def anc_raw(self) -> bytes | None:
        """The whole data of the noise mode read (module 5), e.g. 03 00 00 with ANC on."""
        p = self.s.request(race.mmi_get(race.MMI_ANC))
        if p is None or p.status != 0:
            return None
        return p.data

    def anc_state(self) -> tuple[str | None, int | None]:
        p = self.s.request(race.mmi_get(race.MMI_ANC))
        if p is None or p.status != 0 or not p.data:
            return None, None
        b = p.data[0]
        if 1 <= b <= 4:
            return "anc", b
        if 9 <= b <= 11:
            return "aware", b
        return "off", b

    def anc_gain_raw(self) -> bytes | None:
        p = self.s.request(race.Packet.of(race.ANC, 0, race.ANC_GAIN_READ))
        if p is None or len(p.payload) < 4 or p.payload[0] != 0 or p.payload[1] != race.ANC_GAIN_READ:
            return None
        return p.payload[2:]

    def anc_gain_db(self) -> float | None:
        """First gain of the strength read. The Rail ANC answered D4 FE C8 00 00.. (hardware, 2026-12-12):
        read as little endian that is -3.00 dB (a plausible ANC level), as big endian -110 dB (out of range),
        so little endian is used. PairFree's big-endian reading is not what these earbuds send."""
        raw = self.anc_gain_raw()
        if raw is None:
            return None
        return struct.unpack("<h", raw[:2])[0] / 100.0

    @staticmethod
    def _button_entries(d: bytes) -> list[tuple[int, int, int]]:
        if len(d) % 8 == 1:  # a leading status byte
            d = d[1:]
        out = []
        for at in range(0, len(d) - 7, 8):
            typ, key = d[at], d[at + 1]
            ev = d[at + 2] | (d[at + 3] << 8)
            if key == 0 and typ in BUTTON_GESTURES.values():
                out.append((typ, key, ev))
        return out

    def buttons(self, side: int) -> list[tuple[int, int, int]]:
        """The key map of one earbud. Before anything wrote it, the Rail ANC answers with status only
        (2026-12-12); once written, the response itself carries the four entries (phone log, 2026-12-13).
        A follow-up indication is waited for only when the response has none."""
        q = race.Packet.of(race.BUTTONS_GET, side)
        rsp = self.s.request(q)
        if rsp is not None:
            e = self._button_entries(rsp.payload)
            if e or rsp.status not in (0, -1):
                return e
            ind = self.s.wait_for(lambda p: p.type == race.TYPE_INDICATION and p.id == q.id, 0.7)
            if ind is not None:
                return self._button_entries(ind.payload)
        return []

    def status(self, with_buttons: bool = True) -> Status:
        st = Status()
        st.chip = self.read_chip()
        st.family = self.family or ""
        st.battery = self.battery()
        st.anc_mode, st.anc_raw = self.anc_state()
        if st.anc_mode in ("anc", "aware"):
            db = self.anc_gain_db()
            if db is not None:
                st.level_db = db
                st.level = round(db_to_level(db, st.anc_mode))
        st.eq = self.read_eq()
        if with_buttons:
            for name, side in BUTTON_SIDES.items():
                st.buttons[name] = self.buttons(side)
        return st

    # ---- equaliser

    def read_path(self, coef_key: int = 0, relayed: bool = False) -> PeqPath:
        audio_key, group_base, coef_base = self.keys
        path = self.nv_read(audio_key, relayed=relayed)
        subset_key = group_base
        if len(path) >= 2 and any(path):
            count = race.u16(path, 0)
            for i in range(count):
                at = i * 4
                if at + 5 < len(path) and race.u16(path, at + 2) == 0:
                    subset_key = race.u16(path, at + 4)
                    break
        subset = self.nv_read(subset_key, relayed=relayed)
        if not any(subset):
            subset = bytes((1, 0, 1, 0, 0, 0)) + race.le16(coef_key)
        return PeqPath(path, subset_key, subset, parse_records(subset, coef_base))

    def running_group(self) -> int:
        p = self._ok(self.s.request(race.mmi_get(race.MMI_PEQ)), "the EQ read")
        return p.data[0] if p.data else 0

    def read_eq(self) -> dict:
        self.read_chip()
        path = self.read_path(0)
        idx = self.running_group()
        info = {"group": idx, "groups": len(path.records)}
        if not 1 <= idx <= len(path.records):
            info["mode"] = "unknown"
            return info
        rec = path.records[idx - 1]
        if not rec.custom:
            info["mode"] = EQ_PRESET_NAMES.get(rec.category, f"preset {rec.category}")
            return info
        info["mode"] = "custom"
        d = self.nv_read(race.PEQ_UI_DATA + rec.offset)
        bands = []
        at = 5
        while at + 18 <= len(d):
            if d[at] == 1:
                i32 = lambda o: struct.unpack("<i", d[at + o:at + o + 4])[0] / 100.0
                bands.append({"hz": i32(2), "gain": i32(6), "q": i32(14)})
            at += 18
        info["bands"] = bands
        info["gains"] = [next((b["gain"] for b in bands if abs(b["hz"] - hz) < 1), 0.0) for hz in EQ_BANDS_HZ]
        return info

    def select_preset(self, name: str) -> None:
        if name not in EQ_PRESETS:
            raise RailError(f"unknown preset {name!r}; choose from {', '.join(EQ_PRESETS)}")
        self.read_chip()
        category = EQ_PRESETS[name]
        path = self.read_path(0)
        idx = next((i + 1 for i, r in enumerate(path.records) if not r.custom and r.category == category), 0)
        if idx <= 0:
            raise RailError(f"the earbuds do not list preset {name} (groups: {len(path.records)})")
        self._ok(self.s.request(race.mmi_set_peq_group(idx)), f"selecting EQ group {idx}")
        self._ok(self.s.request(race.mmi_get(race.MMI_PEQ)), "the EQ read-back")

    def select_stored_custom(self, gains: list[float]) -> bool:
        """Re-select the custom group if the earbuds still hold this exact curve; no NV write. True when done."""
        self.read_chip()
        path = self.read_path(0)
        idx = next((i + 1 for i, r in enumerate(path.records) if r.custom and r.offset == 0), 0)
        if idx <= 0:
            return False
        d = self.nv_read(race.PEQ_UI_DATA)
        held = []
        at = 5
        while at + 18 <= len(d):
            if d[at] == 1:
                held.append((struct.unpack("<i", d[at + 2:at + 6])[0] / 100.0, struct.unpack("<i", d[at + 6:at + 10])[0] / 100.0))
            at += 18
        want = list(zip(EQ_BANDS_HZ, gains))
        if len(held) != len(want) or any(abs(h - w) > 0.5 or abs(hg - wg) > 0.05 for (h, hg), (w, wg) in zip(held, want)):
            return False
        self._ok(self.s.request(race.mmi_set_peq_group(idx)), f"selecting EQ group {idx}")
        self._ok(self.s.request(race.mmi_get(race.MMI_PEQ)), "the EQ read-back")
        return True

    def holds_custom(self, curve: CustomEq, relayed: bool = False) -> bool:
        """Whether one earbud (relayed: the other one) has exactly this curve stored: the bands, the filter
        coefficients it plays with, and the custom entry in its EQ list. Each earbud keeps its own copy, and
        the copies can differ (one earbud louder than the other, 2026-12-29)."""
        self.read_chip()
        curve.chip = self.family or "AB1562"
        coef_key = self.keys[2] + race.PEQ_CUSTOM_OFFSET
        self.factory[relayed] = False
        path = self.read_path(0, relayed=relayed)
        if not any(r.custom and r.offset == 0 for r in path.records):
            return False
        n = 5 + 18 * len(EQ_BANDS_HZ)
        ui, want = self.nv_read(race.PEQ_UI_DATA, relayed=relayed), curve.ui_data()
        self.factory[relayed] = ui == FACTORY_EQ_UI
        # on/off and gain of each band (the app rounds the bandwidth field differently, so not every byte)
        if len(ui) < n or any(ui[at] != want[at] or ui[at + 6:at + 10] != want[at + 6:at + 10] for at in range(5, n, 18)):
            return False
        return self.nv_read(coef_key, relayed=relayed) == curve.realtime()

    def other_holds_custom(self, curve: CustomEq) -> bool | None:
        """holds_custom for the other earbud; None when only one earbud is in use."""
        if self.read_partner() is None:
            return None
        # its running EQ group, for the log only: not verified on hardware, so nothing depends on the answer
        self.s.request_relayed(self.partner, race.mmi_get(race.MMI_PEQ), timeout=1.0)
        return self.holds_custom(curve, relayed=True)

    def rewrite_custom_eq(self, curve: CustomEq) -> None:
        """Write a curve the connected earbud already has. A neighbouring curve (1 dB nearer flat) goes first, so
        the earbuds see a change: moving the EQ and moving it back is what cured a mismatch on the real ones."""
        near = [g + 1 if g < 0 else g - 1 for g in curve.gains]
        self.write_custom_eq(CustomEq(near, curve.master_db))
        self.write_custom_eq(curve)

    def _both(self, packet: race.Packet, what: str) -> None:
        """Write to the other earbud (relayed) first, then the connected one, as Airoha's SDK does. With one
        earbud in use only that one is written; the other is put right when it is back (other_holds_custom)."""
        if not self.alone:
            self._ok(self.s.request_relayed(self._need_partner(), packet), f"{what} (other earbud)")
        self._ok(self.s.request(packet), what)

    def backup_eq(self, folder: Path) -> Path:
        """Save the NV keys a custom EQ write touches, from both earbuds, so they can be restored."""
        self.read_chip()
        audio_key, group_base, coef_base = self.keys
        path = self.read_path(0)
        coef_key = coef_base + race.PEQ_CUSTOM_OFFSET
        keys = sorted({audio_key, path.subset_key, coef_key, race.PEQ_UI_DATA, race.PEQ_UI_EXT, race.PEQ_UI_PEAK})
        data = {"chip": self.chip_name, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "group": self.running_group(),
                "connected": {}, "other": {}}
        for k in keys:
            data["connected"][f"{k:04X}"] = self.nv_read(k).hex()
        if self.read_partner():
            for k in keys:
                data["other"][f"{k:04X}"] = self.nv_read(k, relayed=True).hex()
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / f"eq-backup-{time.strftime('%Y%m%d-%H%M%S')}.json"
        f.write_text(json.dumps(data, indent=1))
        for old in sorted(folder.glob("eq-backup-*.json"))[:-20]:  # keep the 20 newest
            old.unlink()
        return f

    def write_custom_eq(self, curve: CustomEq) -> None:
        """The app's custom-curve write (Airoha PEQ, category 101), step by step, stopping at the first refusal."""
        self.read_chip()
        curve.chip = self.family or "AB1562"
        _, _, coef_base = self.keys
        coef_key = coef_base + race.PEQ_CUSTOM_OFFSET  # custom slot 0
        rt = curve.realtime()
        ui = curve.ui_data()
        peak = curve.peak100()
        if self.read_partner() is None and not self.alone:
            self._need_partner()  # it didn't say: stop before writing anything

        # 1. sync the curve to the firmware UI (no answer awaited) and apply it live
        self.s.send(race.Packet(race.PEQ_SYNC_UI, ui + race.le32(peak)))
        self._ok(self.s.request(race.Packet(race.PEQ_REALTIME, b"\x00" + rt)), "the live EQ update")
        # 2. store the curve's UI data, extra data and peak on both earbuds
        self._both(race.nv_write(race.PEQ_UI_DATA, ui), "storing the EQ bands")
        self._both(race.nv_write(race.PEQ_UI_EXT, curve.ui_ext()), "storing the EQ settings")
        # the app's EF20 is 8 bytes (hardware, 2026-12-12): the peak, then 4 zero bytes
        self._both(race.nv_write(race.PEQ_UI_PEAK, race.le32(peak) + bytes(4)), "storing the EQ peak")
        # 3. store the coefficients and add the custom group to the PEQ subset
        path = self.read_path(coef_key)
        self._both(race.nv_write(coef_key, rt), "storing the EQ coefficients")
        self._both(race.nv_write(path.subset_key, updated_subset(path.subset, coef_key)), "updating the EQ group list")
        self._both(race.Packet(race.PEQ_SAVE_STATUS, b"\x00" + race.le16(coef_key)), "saving the EQ")
        # 4. pick the custom group
        path = self.read_path(coef_key)
        idx = next((i + 1 for i, r in enumerate(path.records) if r.custom and r.offset == 0), len(path.records) + 1)
        self._ok(self.s.request(race.mmi_set_peq_group(idx)), f"selecting EQ group {idx}")
        self._ok(self.s.request(race.mmi_get(race.MMI_PEQ)), "the EQ read-back")

    def restore_eq(self, backup: dict) -> None:
        self.read_chip()
        if backup.get("chip") != self.chip_name:
            raise RailError(f"backup is from chip {backup.get('chip')}, these earbuds are {self.chip_name}")
        if backup.get("other"):
            dst = self._need_partner()
            for k, v in backup["other"].items():
                self._ok(self.s.request_relayed(dst, race.nv_write(int(k, 16), bytes.fromhex(v))), f"restoring {k} (other earbud)")
        for k, v in backup["connected"].items():
            self._ok(self.s.request(race.nv_write(int(k, 16), bytes.fromhex(v))), f"restoring {k}")
        g = backup.get("group")
        if g:
            self._ok(self.s.request(race.mmi_set_peq_group(g)), f"selecting EQ group {g}")

    # ---- noise control

    def set_noise(self, mode: str) -> None:
        if mode == "off":
            p = race.Packet.of(race.ANC, 0, race.ANC_OFF, 1)
        elif mode == "anc":
            p = race.Packet.of(race.ANC, 0, race.ANC_ON, ANC_FILTER, ANC_TYPE, 1)
        elif mode == "aware":
            p = race.Packet.of(race.ANC, 0, race.ANC_ON, self.aware_filter, self.aware_type, 1)
        else:
            raise RailError("noise mode must be anc, aware or off")
        self._ok(self.s.request(p), f"switching noise mode to {mode}")

    def set_level(self, level: int, mode: str) -> None:
        """Strength of the mode in force, 0-100 like the app's slider. UNVERIFIED: the earbuds' read answer
        disagrees with PairFree's format (see anc_gain_db), so the CLI only sends this with --experimental."""
        if mode not in ("anc", "aware"):
            raise RailError("a strength only applies in anc or aware mode")
        db = level_to_db(level, mode)
        v = struct.pack(">h", int(db * 100.0))
        self._ok(self.s.request(race.Packet(race.ANC, bytes((0, race.ANC_GAIN_WRITE)) + v * 4)), "setting the strength")

    # ---- buttons

    def set_buttons(self, side: str, changes: dict[str, str], trust_read: bool = False) -> dict[str, str]:
        """Write one earbud's whole key map (the app always writes all four gestures). trust_read: skip the write
        when the earbuds report that very map, to spare their memory.
        Gestures not in changes keep what the earbuds report, or the factory default when the earbuds
        don't report their map (the Rail ANC answers the read with an empty reply, 2026-12-12).
        Returns the map written."""
        if side not in BUTTON_SIDES:
            raise RailError("side must be left or right")
        for g, a in changes.items():
            if g not in BUTTON_GESTURES or a not in BUTTON_ACTIONS:
                raise RailError(f"unknown gesture or action: {g}={a}")
        s = BUTTON_SIDES[side]
        now = button_names(self.buttons(s))
        full = {g: changes.get(g) or now.get(g) or BUTTON_DEFAULTS[g] for g in BUTTON_GESTURES}
        if not (trust_read and full == now):
            self._ok(self.s.request(buttons_frame(side, full)), f"setting the {side} buttons")
        return full

    def set_button(self, side: str, gesture: str, action: str) -> dict[str, str]:
        return self.set_buttons(side, {gesture: action})


# ------------------------------------------------------------------ strength slider <-> dB (SkullcandyGain)

def _range(mode: str) -> tuple[float, float]:
    return ANC_RANGE if mode == "anc" else AWARE_RANGE


def level_to_db(level: float, mode: str) -> float:
    lo, hi = (10 ** (x / 10.0) for x in _range(mode))
    s = min(max(level / 100.0, 0.0), 1.0)
    return 10.0 * math.log10(s * (hi - lo) + lo)


def db_to_level(db: float, mode: str) -> float:
    lo, hi = (10 ** (x / 10.0) for x in _range(mode))
    return min(max((10 ** (db / 10.0) - lo) / (hi - lo), 0.0), 1.0) * 100.0


def buttons_frame(side: str, full: dict[str, str]) -> race.Packet:
    """The key-map write for one earbud: side, then single, double, triple, hold, 8 bytes each:
    <gesture> 00 <action u16 LE> <state: 0E for the double press, else 08> 00 00 00 (the app's bytes)."""
    payload = bytearray([BUTTON_SIDES[side]])
    for g, typ in BUTTON_GESTURES.items():
        ev = BUTTON_ACTIONS[full[g]]
        payload += bytes((typ, 0, ev & 0xFF, ev >> 8, 0x0E if typ == 0x05 else 0x08, 0, 0, 0))
    return race.Packet(race.BUTTONS_SET, bytes(payload))


def button_names(entries: list[tuple[int, int, int]]) -> dict:
    g = {v: k for k, v in BUTTON_GESTURES.items()}
    a = {v: k for k, v in BUTTON_ACTIONS.items()}
    return {g.get(t, hex(t)): a.get(ev, f"0x{ev:04X}") for t, _, ev in entries}
