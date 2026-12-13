"""Read an Android Bluetooth HCI snoop log (btsnoop_hci.log) and pull out the RACE frames.

This is how to check, byte for byte, what the official app sends. The RACE frames can
travel over Bluetooth Classic (RFCOMM serial) or Bluetooth LE (GATT writes and
notifications); both are searched.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from . import race

H4_ACL = 0x02


@dataclass
class Frame:
    time_us: int
    sent: bool          # True = phone -> earbuds
    channel: str        # e.g. "rfcomm dlci 18" or "att handle 0x0012"
    packet: race.Packet


def _records(data: bytes):
    if data[:8] != b"btsnoop\x00":
        raise ValueError("not a btsnoop file (an Android bug report zip holds it under FS/data/misc/bluetooth/logs/)")
    version, datalink = struct.unpack(">II", data[8:16])
    at = 16
    while at + 24 <= len(data):
        orig, incl, flags, drops, ts = struct.unpack(">IIIIq", data[at:at + 24])
        at += 24
        pkt = data[at:at + incl]
        at += incl
        sent = (flags & 1) == 0
        if datalink == 1002:  # H4: first byte is the packet type
            if not pkt or pkt[0] != H4_ACL:
                continue
            pkt = pkt[1:]
        elif datalink == 1001:  # unencapsulated HCI; flags bit 1 = command/event
            if flags & 2:
                continue
        else:
            raise ValueError(f"unsupported btsnoop datalink {datalink}")
        yield ts, sent, pkt


def _l2cap_frames(data: bytes):
    """Reassemble L2CAP frames from ACL fragments: yields (ts, sent, handle, cid, payload)."""
    partial: dict = {}
    for ts, sent, acl in _records(data):
        if len(acl) < 4:
            continue
        hdr, length = struct.unpack("<HH", acl[:4])
        handle, pb = hdr & 0x0FFF, (hdr >> 12) & 0x3
        body = acl[4:4 + length]
        key = (handle, sent)
        if pb in (0, 2):  # start of an L2CAP frame
            if len(body) < 4:
                continue
            l2len, cid = struct.unpack("<HH", body[:4])
            partial[key] = [l2len, cid, bytearray(body[4:]), ts]
        elif pb == 1 and key in partial:
            partial[key][2] += body
        else:
            continue
        l2len, cid, buf, t0 = partial[key]
        if len(buf) >= l2len:
            del partial[key]
            yield t0, sent, handle, cid, bytes(buf[:l2len])


def _rfcomm_payload(frame: bytes):
    """(dlci, payload) of an RFCOMM UIH frame, or None."""
    if len(frame) < 4:
        return None
    addr, ctrl = frame[0], frame[1]
    if (ctrl & 0xEF) != 0xEF:  # UIH
        return None
    dlci = addr >> 2
    if dlci == 0:
        return None
    at = 2
    ln = frame[at] >> 1
    if frame[at] & 1:
        at += 1
    else:
        ln |= frame[at + 1] << 7
        at += 2
    if ctrl & 0x10:  # P/F set on UIH carries a credit byte
        at += 1
    return dlci, frame[at:at + ln]


def extract(path: str) -> list[Frame]:
    with open(path, "rb") as fh:
        data = fh.read()
    parsers: dict = {}
    out: list[Frame] = []

    def feed(ts, sent, chan, payload):
        p = parsers.setdefault((chan, sent), race.Parser())
        for pk in p.feed(payload):
            out.append(Frame(ts, sent, chan, pk))

    for ts, sent, handle, cid, l2 in _l2cap_frames(data):
        if cid == 0x0004:  # ATT (Bluetooth LE)
            if not l2:
                continue
            op = l2[0]
            if op in (0x12, 0x52, 0x1B, 0x1D) and len(l2) >= 3:  # write req/cmd, notification, indication
                h = struct.unpack("<H", l2[1:3])[0]
                feed(ts, sent, f"att handle 0x{h:04X}", l2[3:])
            continue
        if cid >= 0x0040:  # dynamic channel: may be RFCOMM
            r = _rfcomm_payload(l2)
            if r and r[1]:
                feed(ts, sent, f"rfcomm dlci {r[0]} (channel {r[0] >> 1})", r[1])
    return out
