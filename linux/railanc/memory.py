"""Snapshots of everything the earbuds keep in their memory, to see what changes when an earbud resets itself.

Only reads. The earbuds' memory is a list of numbered entries ("NV keys", 0000-FFFF); nobody outside the maker has the
list, so the first run asks for every number once and remembers which ones exist. Later runs read only those.

Some entries may hold pairing keys and addresses. So the full snapshot stays on this computer, readable by its owner
only, the session log leaves these reads out, and the report to share shows an entry's length and a salted
fingerprint (pairing.fingerprint) instead of its content, except for the sound settings and chip facts in SAFE.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import race
from .device import FACTORY_EQ_UI, RailAnc, RailError
from .pairing import fingerprint

LAST_KEY = 0xFFFF
SAVE_EVERY = 256
# Entries whose content is known to be harmless: chip facts, EQ curves and tables.
SAFE = ((0x1001, 0x1003), (0xF230, 0xF2FF), (0xEF00, 0xEF2F))


def write_private(f: Path, data: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(data, out)
    tmp.replace(f)


@dataclass
class Index:
    """Which entries exist, and how far the search has come."""
    file: Path
    next: int = 0
    keys: list[int] = field(default_factory=list)

    @staticmethod
    def load(f: Path) -> "Index":
        if not f.exists():
            return Index(f)
        d = json.loads(f.read_text())
        return Index(f, d["next"], d["keys"])

    def save(self) -> None:
        write_private(self.file, {"next": self.next, "keys": self.keys})

    @property
    def complete(self) -> bool:
        return self.next > LAST_KEY


def _read(rail: RailAnc, key: int, dst: bytes | None = None, again: bool = True) -> bytes | None:
    """An entry's content; empty when it doesn't exist, None when nothing came back."""
    q = race.nv_read(key)
    p = rail.s.request(q, timeout=1.5) if dst is None else rail.s.request_relayed(dst, q, timeout=2.5)
    if p is None and again:  # a lost answer must not look like a missing entry
        return _read(rail, key, dst, again=False)
    return None if p is None else p.data


def search(rail: RailAnc, index: Index, say: Callable[[int, int], None] = lambda key, found: None) -> None:
    """Ask the connected earbud for every number not asked yet. Can be interrupted: it goes on where it stopped."""
    silent = 0
    try:
        while not index.complete:
            data = _read(rail, index.next)
            silent = silent + 1 if data is None else 0
            if silent >= 5:
                index.next -= silent - 1  # ask these again next time
                raise RailError(f"the earbuds stopped answering at entry {index.next:04X}")
            if data:
                index.keys.append(index.next)
            index.next += 1
            if index.next % SAVE_EVERY == 0:
                index.save()
                say(index.next, len(index.keys))
    finally:
        index.save()


def take(rail: RailAnc, keys: list[int], when: str, label: str = "") -> dict:
    """The content of these entries in every earbud in use."""
    dst = rail.read_partner()
    buds = []
    for d in (None, dst) if dst is not None else (None,):
        got = {}
        silent = 0
        for k in keys:
            data = _read(rail, k, d)
            silent = silent + 1 if data is None else 0
            if silent >= 5:
                raise RailError("the earbuds stopped answering; keep them out of the case and try again")
            got[f"{k:04X}"] = None if data is None else data.hex()
        buds.append(got)
    return {"when": when, "label": label, "buds": buds}


def is_factory(bud: dict) -> bool:
    return bud.get(f"{race.PEQ_UI_DATA:04X}") == FACTORY_EQ_UI.hex()


def changes(a: dict, b: dict) -> list[str]:
    """Entries that differ. One that couldn't be read on either side says nothing."""
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k, ""), b.get(k, "")
        if x is not None and y is not None and x != y:
            out.append(k)
    return out


def match(old: list[dict], new: list[dict]) -> list[tuple[int, int]]:
    """Which old earbud is which new one: the earbuds take turns being the connected one, so the most alike belong
    together. Pairs of (old, new) positions."""
    if len(old) == 2 and len(new) == 2:
        straight = len(changes(old[0], new[0])) + len(changes(old[1], new[1]))
        crossed = len(changes(old[0], new[1])) + len(changes(old[1], new[0]))
        return [(1, 0), (0, 1)] if crossed < straight else [(0, 0), (1, 1)]
    return min(([(i, j)] for i in range(len(old)) for j in range(len(new))),
               key=lambda p: len(changes(old[p[0][0]], new[p[0][1]])))


def _shown(key: str, value: str | None, salt: bytes, addresses: list[bytes]) -> str:
    if value is None:
        return "no answer"
    d = bytes.fromhex(value)
    if not d:
        return "absent"
    if any(lo <= int(key, 16) <= hi for lo, hi in SAFE):
        return f"{len(d)} bytes: {race.hexs(d[:48])}{' ...' if len(d) > 48 else ''}"
    note = "all 00" if not any(d) else "all FF" if set(d) == {0xFF} else "#" + fingerprint(salt, d)
    if any(a in d or a[::-1] in d for a in addresses):
        note += ", HOLDS THIS COMPUTER'S ADDRESS"
    return f"{len(d)} bytes, {note}"


def report(snaps: list[dict], salt: bytes, addresses: list[bytes]) -> list[str]:
    """What can be shared about the newest snapshot, and what changed since the one before. addresses: this computer's
    Bluetooth addresses, to spot where the pairings are kept."""
    new = snaps[-1]
    show = lambda k, v: _shown(k, v, salt, addresses)  # noqa: E731
    names = ("connected earbud", "other earbud")
    out = [f"snapshot {new['when']} {new['label']}".rstrip()]
    for name, bud in zip(names, new["buds"]):
        out.append(f"{name}: {sum(1 for v in bud.values() if v)} entries, " +
                   ("ON FACTORY SETTINGS" if is_factory(bud) else "not on factory settings"))
    if len(new["buds"]) == 2:
        a, b = new["buds"]
        diff = changes(a, b)
        out += ["", f"== entries that differ between the two earbuds: {len(diff)}"]
        out += [f"{k}: {show(k, a.get(k, ''))}  |  {show(k, b.get(k, ''))}" for k in diff]
    if len(snaps) > 1:
        old = snaps[-2]
        for i, j in match(old["buds"], new["buds"]):
            a, b = old["buds"][i], new["buds"][j]
            diff = changes(a, b)
            out += ["", f"== {names[j]} now, compared with {old['when']} {old['label']}".rstrip() + f": {len(diff)} entries changed"]
            out += [f"{k}: {show(k, a.get(k, ''))}  ->  {show(k, b.get(k, ''))}" for k in diff]
    out += ["", "== all entries of the connected earbud"]
    out += [f"{k}: {show(k, v)}" for k, v in new["buds"][0].items()]
    return out
