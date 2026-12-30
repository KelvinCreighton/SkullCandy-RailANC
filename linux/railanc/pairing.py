"""What each earbud remembers about the devices it was paired with, for finding out why pairings get lost.

Pairing leaves a secret "link key" on both sides. If an earbud no longer has the key a phone or laptop holds,
that device has to be paired again. Each earbud has its own memory, so this asks both and compares them.

The keys themselves are secrets: they are never logged, printed or stored. Each becomes a short fingerprint
(HMAC with a random salt that stays on this computer), enough to see "same key" or "different key". The frames
that carry them are hidden from the session logs (race.Packet.describe).

The three reads come from Airoha research (github.com/auracast-research/race-toolkit) and need not work:
the Rail ANC refuses keys and address (status 255) and answers the firmware one, seen 2026-12-30. Every outcome, refusals included, is reported and none is an error.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field

from . import race
from .device import RailAnc

KEY_AT, KEY_SIZE, RECORD_STRIDE = 9, 16, 23  # status, count, reserved, then per device: address (6), key (16), 1 more


def fingerprint(salt: bytes, secret: bytes) -> str:
    return hmac.new(salt, secret, hashlib.sha256).hexdigest()[:8]


@dataclass
class BudMemory:
    keys: list[str] | None = None  # fingerprints; None when the earbud didn't say
    keys_note: str = ""            # why not
    role: str = "?"
    ident: str = "?"               # fingerprint of the earbud's own address: tells which earbud this is
    firmware: str = "?"

    def describe(self) -> str:
        keys = self.keys_note if self.keys is None else f"{len(self.keys)} [{', '.join(self.keys)}]"
        return f"id {self.ident}, role {self.role}, firmware {self.firmware}, pairing keys: {keys}"


@dataclass
class PairingMemory:
    connected: BudMemory = field(default_factory=BudMemory)
    other: BudMemory | None = None  # None: only one earbud in use

    def verdict(self) -> str:
        if self.other is None:
            return "only one earbud in use, nothing to compare"
        a, b = self.connected.keys, self.other.keys
        if a is None or b is None:
            return "can't compare the earbuds' pairing keys"
        return "both earbuds hold the same pairing keys" if set(a) == set(b) else "THE EARBUDS HOLD DIFFERENT PAIRING KEYS"

    def lines(self) -> list[str]:
        return ["connected earbud: " + self.connected.describe(),
                "other earbud: " + (self.other.describe() if self.other else "not in use"),
                self.verdict()]


def parse_keys(p: race.Packet | None, salt: bytes) -> tuple[list[str] | None, str]:
    if p is None:
        return None, "no answer"
    d = p.payload
    if not d or d[0] != 0:
        return None, f"refused (status {d[0]})" if d else "empty answer"
    if len(d) < 2:
        return None, "status only"
    n = d[1]
    if n > 16 or (n and len(d) < KEY_AT + (n - 1) * RECORD_STRIDE + KEY_SIZE):
        return None, f"unknown layout ({len(d)} bytes, count {n})"
    out = []
    for i in range(n):
        key = d[KEY_AT + i * RECORD_STRIDE:][:KEY_SIZE]
        out.append("blank" if key in (bytes(KEY_SIZE), b"\xff" * KEY_SIZE) else fingerprint(salt, key))
    return out, ""


def _read(rail: RailAnc, salt: bytes, dst: bytes | None) -> BudMemory:
    def ask(cmd: int) -> race.Packet | None:
        q = race.Packet(cmd)
        return rail.s.request(q, timeout=1.0) if dst is None else rail.s.request_relayed(dst, q, timeout=1.5)

    m = BudMemory()
    a = ask(race.BD_ADDRESS)
    if a is not None and a.status == 0 and len(a.payload) >= 8:
        m.role = str(a.payload[1])
        m.ident = fingerprint(salt, a.payload[2:8])
    v = ask(race.BUILD_VERSION)
    if v is not None:
        text = " ".join("".join(chr(b) if 32 <= b < 127 else " " for b in v.payload).split())
        m.firmware = text or f"status {v.status}"
    m.keys, m.keys_note = parse_keys(ask(race.LINK_KEYS), salt)
    return m


def read_memory(rail: RailAnc, salt: bytes) -> PairingMemory:
    """Ask both earbuds. Only reads."""
    out = PairingMemory(_read(rail, salt, None))
    dst = rail.read_partner()
    if dst is not None:
        out.other = _read(rail, salt, dst)
    return out
