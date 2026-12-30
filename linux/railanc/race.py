"""Airoha RACE framing: the command protocol the Rail ANC's chip (Airoha AB1562) speaks.

Frame:  05 <type> <length u16 LE> <command id u16 LE> <payload>
        length counts the id and the payload. No checksum.
Types:  5A command (expects a reply), 5B response, 5C command without response, 5D indication.

Constants below come from PairFree's tables (data/jbl/commands.json "airoha",
docs/skullcandy/PROTOCOL.md) which were read from Airoha's SDK inside the
Skullcandy and JBL Android apps. See docs/PROTOCOL.md for what is verified.
"""

from __future__ import annotations

from dataclasses import dataclass, field

START = 0x05
TYPE_COMMAND = 0x5A
TYPE_RESPONSE = 0x5B
TYPE_COMMAND_NO_RESPONSE = 0x5C
TYPE_INDICATION = 0x5D

# Command ids
PUSH_STATUS = 0x0006
VOICE_CONTROL = 0x0001      # Skullcandy (Rail): 01 00 <10 on | 00 off>
BUTTONS_SET = 0x0003        # Skullcandy (Rail): key map write
BUTTONS_GET = 0x0007        # Skullcandy (Rail): key map read, payload <side>
VOICE_LANGUAGE = 0x0009     # Skullcandy (Rail): read with payload 01
CASE_BATTERY = 0x000B
MMI_SET = 0x0900
MMI_GET = 0x0901
PEQ_SAVE_STATUS = 0x09FD
NV_READ = 0x0A00
NV_WRITE = 0x0A01
AGENT_CHANNEL = 0x0CD4
BATTERY = 0x0CD6
RELAY_DST = 0x0D00
RELAY = 0x0D01
PEQ_REALTIME = 0x0E03
ANC = 0x0E06
PEQ_SYNC_UI = 0x0E2B
LINK_KEYS = 0x0CC0
BD_ADDRESS = 0x0CD5
BUILD_VERSION = 0x1E08
FIRMWARE = 0x1C07
SKU_READ = 0x0043
SERIAL_READ = 0x0041

MMI_PEQ = 0x0000
MMI_ANC = 0x0005

NV_NVDM_VERSION = 0x1001
NV_CHIP_NAME = 0x1002
NV_MODEL_NAME = 0x1003

# PEQ NV keys
PEQ_AUDIO_PATH = 0xF233
PEQ_GROUP_BASE = 0xF234
PEQ_COEF_BASE = 0xF260
PEQ_AUDIO_PATH_V3 = 0xE401
PEQ_GROUP_BASE_V3 = 0xE402
PEQ_COEF_BASE_V3 = 0xE410
PEQ_CUSTOM_OFFSET = 28
PEQ_UI_DATA = 0xEF00
PEQ_UI_EXT = 0xEF10
PEQ_UI_PEAK = 0xEF20
PEQ_READ_LENGTH = 1000
PEQ_PARTNER_DST = 5

# ANC sub-commands (payload of 0E06): 00 <sub> ...
ANC_ON = 0x0A
ANC_OFF = 0x0B
ANC_GAIN_READ = 0x0D
ANC_GAIN_WRITE = 0x0E

NAMES = {
    0x0001: "voice_control", 0x0003: "buttons_set", 0x0006: "push_status", 0x0007: "buttons_get",
    0x0009: "voice_language", 0x000B: "case_battery", 0x0041: "serial_read", 0x0043: "sku_read",
    0x0900: "mmi_set", 0x0901: "mmi_get", 0x09FD: "peq_save_status", 0x0A00: "nv_read", 0x0A01: "nv_write",
    0x0CD4: "agent_channel", 0x0CD6: "battery", 0x0D00: "relay_dst", 0x0D01: "relay", 0x0E03: "peq_realtime",
    0x0E06: "anc", 0x0E2B: "peq_sync_ui", 0x1C07: "firmware", 0x2C82: "config_set", 0x2C83: "config_get",
}
NAMES.update({LINK_KEYS: "link_keys", BD_ADDRESS: "bd_address", BUILD_VERSION: "build_version"})
PRIVATE = (LINK_KEYS, BD_ADDRESS)  # their answers hold pairing secrets or addresses: never logged
TYPE_NAMES = {0x5A: "cmd", 0x5B: "rsp", 0x5C: "cmd-nr", 0x5D: "ind"}


def u16(d: bytes, at: int) -> int:
    return d[at] | (d[at + 1] << 8)


def le16(v: int) -> bytes:
    return bytes((v & 0xFF, (v >> 8) & 0xFF))


def le32(v: int) -> bytes:
    v &= 0xFFFFFFFF
    return bytes((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, (v >> 24) & 0xFF))


def hexs(b: bytes) -> str:
    return b.hex(" ").upper()


@dataclass(frozen=True)
class Packet:
    id: int
    payload: bytes = b""
    type: int = TYPE_COMMAND

    def bytes(self) -> bytes:
        n = len(self.payload) + 2
        if n > 0xFFFF:
            raise ValueError("payload too long")
        return bytes((START, self.type)) + le16(n) + le16(self.id) + self.payload

    @staticmethod
    def of(cmd_id: int, *b: int) -> "Packet":
        return Packet(cmd_id, bytes(x & 0xFF for x in b))

    @staticmethod
    def parse_hex(text: str) -> "Packet":
        raw = bytes.fromhex(text.replace(" ", "").replace(":", ""))
        if len(raw) < 6 or raw[0] != START:
            raise ValueError("not a RACE frame (must start with 05)")
        n = u16(raw, 2)
        if len(raw) != 4 + n:
            raise ValueError(f"length field says {n} but frame carries {len(raw) - 4}")
        return Packet(u16(raw, 4), raw[6:], raw[1])

    @property
    def moduled(self) -> bool:
        return self.id in (MMI_GET, MMI_SET)

    @property
    def status(self) -> int:
        """Status byte of a response/indication (0 = OK); -1 when there is none."""
        if self.type in (TYPE_COMMAND, TYPE_COMMAND_NO_RESPONSE) or self.id == NV_READ:
            return -1
        at = 2 if self.moduled else 0
        return self.payload[at] if at < len(self.payload) else -1

    @property
    def data(self) -> bytes:
        """What follows the status (and module id); for an NV read answer, the key's data."""
        p = self.payload
        if self.type in (TYPE_COMMAND, TYPE_COMMAND_NO_RESPONSE):
            return p
        if self.id == NV_READ:
            if len(p) < 2:
                return b""
            n = max(0, min(u16(p, 0), len(p) - 2))
            return p[2:2 + n]
        if self.moduled:
            return p[min(3, len(p)):]
        return p[min(1, len(p)):]

    @property
    def private(self) -> bool:
        """Whether this is an answer (direct or relayed) that must not be written down."""
        if self.type in (TYPE_COMMAND, TYPE_COMMAND_NO_RESPONSE):
            return False
        if self.id == RELAY:  # also when the inner frame is cut short: look at its id, not at the whole
            return len(self.payload) >= 8 and u16(self.payload, 6) in PRIVATE
        return self.id in PRIVATE

    def describe(self, hide: bool = True) -> str:
        name = NAMES.get(self.id, f"0x{self.id:04X}")
        if hide and self.private:
            return f"[{TYPE_NAMES.get(self.type, hex(self.type))} {name}] (private answer, {len(self.payload)} bytes, not logged)"
        return f"[{TYPE_NAMES.get(self.type, hex(self.type))} {name}] {hexs(self.bytes())}"

    def __str__(self) -> str:
        return self.describe()


# Helpers that build common commands

def nv_read(key: int, length: int = PEQ_READ_LENGTH) -> Packet:
    return Packet(NV_READ, le16(key) + le16(length))


def nv_write(key: int, data: bytes) -> Packet:
    return Packet(NV_WRITE, le16(key) + data)


def mmi_get(module: int) -> Packet:
    return Packet.of(MMI_GET, module & 0xFF, module >> 8)


def mmi_set_peq_group(index: int) -> Packet:
    return Packet.of(MMI_SET, 0, 0, index)


def relay(dst: bytes, inner: Packet) -> Packet:
    return Packet(RELAY, dst + inner.bytes())


def unwrap_relay(p: Packet) -> Packet | None:
    """A relayed answer: indication 0D01 whose payload is the 2-byte destination, then the other earbud's frame."""
    if p.type != TYPE_INDICATION or p.id != RELAY or len(p.payload) < 8:
        return None
    raw = p.payload[2:]
    n = u16(raw, 2)
    if len(raw) < 4 + n or n < 2:
        return None
    return Packet(u16(raw, 4), raw[6:4 + n], raw[1])


class Parser:
    """Splits a byte stream into Packets by their length field; skips junk before a frame start."""

    MAX_LENGTH = 1100
    _TYPES = (TYPE_COMMAND, TYPE_RESPONSE, TYPE_COMMAND_NO_RESPONSE, TYPE_INDICATION)

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[Packet]:
        self.buf += data
        out: list[Packet] = []
        while True:
            start = self._find_start()
            if start is None:
                self.buf = bytearray(b"\x05") if self.buf[-1:] == b"\x05" else bytearray()
                break
            if start:
                del self.buf[:start]
            if len(self.buf) < 6:
                break
            n = u16(self.buf, 2)
            if n < 2 or n > self.MAX_LENGTH:
                del self.buf[:1]
                continue
            if len(self.buf) < 4 + n:
                break
            out.append(Packet(u16(self.buf, 4), bytes(self.buf[6:4 + n]), self.buf[1]))
            del self.buf[:4 + n]
        return out

    def _find_start(self) -> int | None:
        b = self.buf
        for i in range(len(b)):
            if b[i] != START:
                continue
            if i + 1 >= len(b) or b[i + 1] in self._TYPES:
                return i
        return None
