"""Bluetooth plumbing: find the earbuds, find their RACE serial channel (SDP), talk RACE over RFCOMM.

Uses only the Python standard library (socket.AF_BLUETOOTH), which Fedora's python3 supports.
The earbuds must already be paired and connected in KDE's Bluetooth settings.
"""

from __future__ import annotations

import os
import re
import select
import socket
import subprocess
import time
import uuid as uuidlib
from dataclasses import dataclass, field

from . import race

# The RACE serial service UUIDs seen in Airoha-based apps. PairFree reads the Rail's as
# FFEEDDCC-BBAA-9988-7766-554433221100 from the Skullcandy SDK; JBL's Airoha models use
# 00000000-0000-0000-0099-AABBCCDDEEFF (the same bytes reversed). Both are checked.
SKULLCANDY_RACE_UUID = uuidlib.UUID("ffeeddcc-bbaa-9988-7766-554433221100")
RACE_UUIDS = {
    uuidlib.UUID("ffeeddcc-bbaa-9988-7766-554433221100"),
    uuidlib.UUID("00000000-0000-0000-0099-aabbccddeeff"),
}

SDP_PSM = 1
UUID_L2CAP = 0x0100
UUID_RFCOMM = 0x0003
ATTR_SERVICE_CLASS_IDS = 0x0001
ATTR_PROTOCOL_DESCRIPTORS = 0x0004
ATTR_SERVICE_NAME = 0x0100

BASE_UUID_SUFFIX = "-0000-1000-8000-00805f9b34fb"
WELL_KNOWN = {
    0x1101: "Serial Port", 0x1108: "Headset", 0x110A: "Audio Source", 0x110B: "Audio Sink",
    0x110C: "AV Remote Target", 0x110E: "AV Remote", 0x111E: "Handsfree", 0x1112: "Headset AG",
    0x111F: "Handsfree AG", 0x1200: "PnP Information", 0x1131: "Headset HS",
}


class BtError(Exception):
    pass


# ------------------------------------------------------------------ finding the device

def paired_devices() -> list[tuple[str, str]]:
    """(address, name) of devices BlueZ knows, via bluetoothctl."""
    out = ""
    for args in (["bluetoothctl", "devices", "Paired"], ["bluetoothctl", "paired-devices"], ["bluetoothctl", "devices"]):
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=10)
        except FileNotFoundError:
            raise BtError("bluetoothctl not found: install BlueZ (sudo dnf install bluez)")
        except subprocess.TimeoutExpired:
            continue
        if r.returncode == 0 and "Device " in r.stdout:
            out = r.stdout
            break
    devs = []
    for line in out.splitlines():
        m = re.search(r"Device ([0-9A-F:]{17}) (.*)", line, re.I)
        if m:
            devs.append((m.group(1).upper(), m.group(2).strip()))
    return devs


def is_connected(address: str) -> bool:
    try:
        r = subprocess.run(["bluetoothctl", "info", address], capture_output=True, text=True, timeout=10)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return "Connected: yes" in r.stdout


def find_rail(name_hint: str = "rail") -> str | None:
    matches = [a for a, n in paired_devices() if name_hint.lower() in n.lower()]
    return matches[0] if matches else None


# ------------------------------------------------------------------ SDP (service discovery)

def _de_parse(buf: bytes, at: int = 0):
    """Parse one SDP data element; returns (value, next_offset). Sequences become lists, UUIDs uuid.UUID or int."""
    h = buf[at]
    typ, size = h >> 3, h & 7
    at += 1
    if typ == 0:
        return None, at
    if size < 5:
        n = (1, 2, 4, 8, 16)[size]
    else:
        lb = (1, 2, 4)[size - 5]
        n = int.from_bytes(buf[at:at + lb], "big")
        at += lb
    raw = buf[at:at + n]
    nxt = at + n
    if typ == 1:
        return int.from_bytes(raw, "big"), nxt
    if typ == 2:
        return int.from_bytes(raw, "big", signed=True), nxt
    if typ == 3:
        if n == 16:
            return uuidlib.UUID(bytes=bytes(raw)), nxt
        return int.from_bytes(raw, "big"), nxt
    if typ in (4, 8):
        return bytes(raw).decode("utf-8", "replace").rstrip("\x00"), nxt
    if typ == 5:
        return bool(raw[0]), nxt
    if typ in (6, 7):
        items, p = [], 0
        while p < len(raw):
            v, p = _de_parse(raw, p)
            items.append(v)
        return items, nxt
    return bytes(raw), nxt


@dataclass
class Service:
    name: str
    classes: list = field(default_factory=list)
    channel: int | None = None

    def class_names(self) -> list[str]:
        out = []
        for c in self.classes:
            if isinstance(c, int):
                out.append(WELL_KNOWN.get(c, f"0x{c:04X}"))
            else:
                s = str(c)
                if s.endswith(BASE_UUID_SUFFIX) and s.startswith("0000"):
                    v = int(s[4:8], 16)
                    out.append(WELL_KNOWN.get(v, f"0x{v:04X}"))
                else:
                    out.append(s.upper())
        return out

    @property
    def is_race(self) -> bool:
        return any(isinstance(c, uuidlib.UUID) and c in RACE_UUIDS for c in self.classes)

    @property
    def is_skullcandy_race(self) -> bool:
        """The channel the Skullcandy app itself opens (its SDK's UUID for the Rail models)."""
        return SKULLCANDY_RACE_UUID in self.classes


def sdp_services(address: str, timeout: float = 10.0) -> list[Service]:
    """Every service record the device advertises, with its RFCOMM channel."""
    try:
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    except (AttributeError, OSError) as e:
        raise BtError(f"this Python has no Bluetooth socket support ({e})")
    s.settimeout(timeout)
    try:
        s.connect((address, SDP_PSM))
    except OSError as e:
        s.close()
        raise BtError(f"could not open service discovery to {address}: {e}. Are the earbuds on and connected?")
    try:
        pattern = bytes((0x35, 3, 0x19)) + UUID_L2CAP.to_bytes(2, "big")
        attrs = bytes((0x35, 5, 0x0A, 0x00, 0x00, 0xFF, 0xFF))
        cont = b"\x00"
        data = b""
        tid = 1
        while True:
            params = pattern + (0xFFF0).to_bytes(2, "big") + attrs + cont
            s.send(bytes((0x06,)) + tid.to_bytes(2, "big") + len(params).to_bytes(2, "big") + params)
            rsp = s.recv(4096)
            if not rsp or rsp[0] != 0x07:
                raise BtError(f"unexpected SDP reply: {rsp[:8].hex()}")
            count = int.from_bytes(rsp[5:7], "big")
            data += rsp[7:7 + count]
            cont = rsp[7 + count:]
            tid += 1
            if not cont or cont[0] == 0:
                break
    finally:
        s.close()

    records, _ = _de_parse(data)
    services = []
    for rec in records or []:
        attrs_map = {}
        for i in range(0, len(rec) - 1, 2):
            attrs_map[rec[i]] = rec[i + 1]
        svc = Service(name=str(attrs_map.get(ATTR_SERVICE_NAME, "") or ""))
        cls = attrs_map.get(ATTR_SERVICE_CLASS_IDS)
        if isinstance(cls, list):
            svc.classes = cls
        pdl = attrs_map.get(ATTR_PROTOCOL_DESCRIPTORS)
        if isinstance(pdl, list):
            for proto in pdl:
                if isinstance(proto, list) and len(proto) >= 2 and proto[0] == UUID_RFCOMM:
                    svc.channel = proto[1]
        services.append(svc)
    return services


def pick_race_channel(services) -> int | None:
    """The Skullcandy app's own RACE channel if offered, else Airoha's generic one."""
    race_svcs = sorted((s for s in services if s.is_race and s.channel), key=lambda s: not s.is_skullcandy_race)
    return race_svcs[0].channel if race_svcs else None


def find_race_channel(address: str) -> int | None:
    return pick_race_channel(sdp_services(address))


# ------------------------------------------------------------------ RACE session over RFCOMM

class RaceSession:
    """A RACE conversation over one RFCOMM channel. Every frame in and out is logged."""

    def __init__(self, address: str, channel: int, log=None, verbose: bool = False):
        self.address = address
        self.channel = channel
        self.verbose = verbose
        self.log_lines: list[str] = []
        self._log = log
        self.parser = race.Parser()
        self.pending: list[race.Packet] = []  # received, not yet consumed
        self.indications: list[race.Packet] = []
        self.sock: socket.socket | None = None
        self.t0 = time.monotonic()
        self.quiet = False  # True: frames aren't written down (they may hold pairing secrets)

    def __enter__(self):
        if self.sock is None:
            self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def open(self) -> None:
        try:
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        except (AttributeError, OSError) as e:
            raise BtError(f"this Python has no Bluetooth socket support ({e})")
        for attempt in range(4):
            s.settimeout(10)
            try:
                s.connect((self.address, self.channel))
                break
            except OSError as e:
                s.close()
                # EBUSY: the earbuds have not let go of the previous connection yet (seen 2026-12-12)
                if e.errno == 16 and attempt < 3:
                    time.sleep(1.5)
                    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                    continue
                raise BtError(f"could not open RFCOMM channel {self.channel} on {self.address}: {e}")
        s.setblocking(False)
        self.sock = s
        self._note(f"opened RFCOMM {self.address} channel {self.channel}")

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None
                self._note("closed")
        if self._log:
            self._log.close()
            self._log = None

    def _note(self, text: str) -> None:
        line = f"{time.monotonic() - self.t0:8.3f} {text}"
        self.log_lines.append(line)
        if self._log:
            self._log.write(line + "\n")
            self._log.flush()
        if self.verbose:
            print("   ", line)

    def send(self, p: race.Packet) -> None:
        assert self.sock
        if not self.quiet:
            self._note(f"TX {p.describe()}")
        data = p.bytes()
        view = memoryview(data)
        while view:
            _, w, _ = select.select([], [self.sock], [], 5)
            if not w:
                raise BtError("timed out sending to the earbuds")
            n = self.sock.send(view)
            view = view[n:]

    def _pump(self, timeout: float) -> None:
        assert self.sock
        r, _, _ = select.select([self.sock], [], [], max(0.0, timeout))
        if not r:
            return
        try:
            data = self.sock.recv(4096)
        except BlockingIOError:
            return
        except OSError as e:
            raise BtError(f"connection to the earbuds dropped: {e}")
        if not data:
            raise BtError("the earbuds closed the connection")
        for p in self.parser.feed(data):
            if not self.quiet:
                self._note(f"RX {p.describe()}")
            self.pending.append(p)

    def wait_for(self, match, timeout: float = 3.0) -> race.Packet | None:
        """First received packet for which match(p) is true (others are kept as indications)."""
        deadline = time.monotonic() + timeout
        while True:
            for i, p in enumerate(self.pending):
                if match(p):
                    del self.pending[i]
                    return p
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            self._pump(min(left, 0.25))

    def request(self, p: race.Packet, timeout: float = 3.0) -> race.Packet | None:
        """Send a command and wait for the response with the same id."""
        self.send(p)
        return self.wait_for(lambda q: q.type == race.TYPE_RESPONSE and q.id == p.id, timeout)

    def request_indication(self, p: race.Packet, timeout: float = 1.5) -> tuple[race.Packet | None, race.Packet | None]:
        """Send a command whose data comes back as a separate indication after the status-only response
        (seen on the Rail ANC for the battery read, 2026-12-12). Returns (response, indication)."""
        rsp = self.request(p)
        if rsp is None or rsp.status not in (0, -1):
            return rsp, None
        ind = self.wait_for(lambda q: q.type == race.TYPE_INDICATION and q.id == p.id, timeout)
        return rsp, ind

    def request_relayed(self, dst: bytes, inner: race.Packet, timeout: float = 4.0,
                        indication: bool = False) -> race.Packet | None:
        """Send a command to the *other* earbud through the one we are connected to; return its answer
        (with indication=True: its follow-up indication instead of the status-only response)."""
        self.send(race.relay(dst, inner))
        want = race.TYPE_INDICATION if indication else race.TYPE_RESPONSE

        def match(q: race.Packet) -> bool:
            if q.type == race.TYPE_RESPONSE and q.id == race.RELAY and q.status not in (0, -1):
                return True  # relay refused
            if q.type == race.TYPE_INDICATION and q.id == race.RELAY:
                u = race.unwrap_relay(q)
                return u is not None and u.id == inner.id and u.type == want
            return False

        q = self.wait_for(match, timeout)
        if q is None:
            return None
        if q.type == race.TYPE_RESPONSE:
            self._note(f"relay refused with status {q.status}")
            return None
        return race.unwrap_relay(q)

    def drain(self, seconds: float = 0.3) -> list[race.Packet]:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._pump(end - time.monotonic())
        got, self.pending = self.pending, []
        return got
