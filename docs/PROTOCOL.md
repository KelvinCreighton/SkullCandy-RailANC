# Rail ANC control protocol: notes and verification status

Model: Skullcandy Rail ANC, model S2IPW (SKU S2IPW-P740), app product id 0x15, enum `railANC`.

Legend:
- **VERIFIED-LIB**: checked byte for byte against the output of the real vendor library.
- **FROM-APP**: read from the Skullcandy app's code by PairFree's static analysis
  (Dart snapshot through Blutter, Java through a decompiler). Not yet seen on the air.
- **INFERRED**: a reasonable reading that the app's code doesn't settle.
- **HW-OK / HW-FAIL**: tried on real Rail ANC earbuds (2026-12-12). Recordings of the working commands are in `spec/vectors/conversations/hw-*.txt`.

## 1. Chip and transport

| Fact | Status |
|---|---|
| Chip family Airoha (app's `SKDYProductModelInfo.chip()`), SDK config `T80_PLUS`, chip AB1562 | FROM-APP |
| All Rail ANC features go over Airoha RACE (`AIROHA_RACE` / `AIROHA_RACE_CUSTOM`); no AT, no RPC | FROM-APP |
| Transport is Bluetooth Classic SPP (RFCOMM); manifest connection type `bluetoothClassic` | FROM-APP |
| SPP UUID `FFEEDDCC-BBAA-9988-7766-554433221100` (read on the Rail; the Rail ANC entry was lost by the decompiler and is assumed the same) | FROM-APP / INFERRED |
| The RFCOMM channel number is found with SDP at run time (`railanc services`) | design |
| SDP on a real Rail ANC (2026-12-12) lists **two** RACE-style serial services: ch 3 `SerialPort` (`00000000-0000-0000-0099-AABBCCDDEEFF`, Airoha generic) and ch 18 `Skullcandy` (`FFEEDDCC-BBAA-9988-7766-554433221100`). This confirms the Rail ANC uses the Rail's UUID. Also: ch 19 `Skullcandy_Audio` (`351178D6-...`, Bragi's), ch 5 `Airoha_IAP2`, ch 17 `Spotify`, HFP/HSP 1-2, A2DP/AVRCP, HID_TEST. railanc prefers ch 18, the app's | HW-OK |

## 2. RACE framing

`05 <type> <len u16 LE> <id u16 LE> <payload>`. The length counts the id and the payload.
Types: `5A` command, `5B` response, `5C` command without response, `5D` indication.
A response payload starts with a status byte (`00` = OK). Module reads/writes (`0900`,
`0901`) put a 2-byte module id before the status. NV reads answer with `len u16` + data
and no status. **FROM-APP** (Airoha SDK; the same framing is used by JBL's Airoha models)

## 3. Commands used

| What | Frame | Status |
|---|---|---|
| Chip name | `05 5A 06 00 00 0A 02 10 E8 03` (NV read key 0x1002, 1000 bytes) | FROM-APP |
| Battery (connected bud) | `05 5A 03 00 D6 0C 00` → data `<role> <level>` | FROM-APP |
| Case battery | `05 5A 02 00 0B 00` → data `<level>` | FROM-APP |
| Other bud's address for relay | `05 5A 02 00 00 0D` → pairs `<type> <id>`; type 5 = partner | FROM-APP |
| Relay to other bud | `05 5A <len> 01 0D <dst 2 bytes> <whole inner frame>`; answer is indication `0D01` wrapping the partner's frame | FROM-APP |
| Noise mode read | `05 5A 04 00 01 09 05 00` (module 5) → first data byte 1-4 ANC, 9-11 Stay-Aware, else off | FROM-APP |
| ANC on | `05 5A 07 00 06 0E 00 0A 03 00 01` (filter 3, type 0) | FROM-APP |
| Stay-Aware on | `05 5A 07 00 06 0E 00 0A 04 04 01` (filter 4, type 4) | FROM-APP |
| Noise off | `05 5A 05 00 06 0E 00 0B 01` | FROM-APP |
| Strength read | `05 5A 04 00 06 0E 00 0D` → `<status> 0D <gain s16 BE, dB×100>` | FROM-APP |
| Strength write | `05 5A 0C 00 06 0E 00 0E <g><g><g><g>` (the same s16 BE four times) | FROM-APP |
| Slider ↔ dB | `dB = 10·log10(x·(10^(max/10) − 10^(min/10)) + 10^(min/10))`; ANC −20..0, Stay-Aware −90..+6 | FROM-APP |
| Buttons read | `05 5A 03 00 07 00 <side>` (1 left, 2 right) → 8-byte entries `<gesture> <key> <event u16 LE> <state ×4>` | FROM-APP |
| Buttons write | `05 5A <len> 03 00 <side>` + the four entries; state `0E` for double press, `08` otherwise | FROM-APP |

Gestures: `00` single, `05` double, `06` triple, `02` hold. Events: `60` play/pause, `94`
Stay-Aware toggle, `5A` next, `5B` previous, `0A` vol up, `0B` vol down, `BE` Spotify,
`C0` photo, `33` voice assistant, `00` none. **FROM-APP**

## 4. Equaliser

### Presets
The earbuds hold the preset curves as PEQ *groups*. Rail ANC numbering: **Music 1, Bass
Boost 2, Podcast 3**, custom 101 (`SKDYEqualizerModeUtils`). **FROM-APP**

Selecting a preset (Airoha `setEQSetting(n, null)`):
1. NV read the audio path (`F233` on AB1562). It names the PEQ subset key (default `F234`).
2. NV read the subset. It lists groups as `<count u16>` then per group `<n u16> ... <coef key u16> ...`.
3. Find the group whose category is n. Non-custom groups count 1, 2, 3 in order.
4. `05 5A 05 00 00 09 00 00 <index>` (module 0 set), then read back with `05 5A 04 00 01 09 00 00`.

No NV write is involved. **FROM-APP**

### Custom 5-band EQ
App: 5 bands at **60, 250, 1000, 4000, 12000 Hz**, all peak filters, **Q 0.91**, gains
**−12..+12 dB**, custom category **101**, sample rates 44.1 and 48 kHz. **FROM-APP**

The bands become biquad coefficients via Airoha's `libnative-peq-serialize.so`.
`railanc/peq.py` reproduces it:
- JBL variant (`libnative-peq.so`): 30/30 library vectors identical, coefficients and
  peak. **VERIFIED-LIB**
- Serialize variant (the one Skullcandy ships): 10/10 library vectors identical when Q is
  passed as single precision. **VERIFIED-LIB**
- How the Skullcandy SDK converts the float Q to double (`Float.toString` vs. widening)
  is copied from PairFree. It can change at most the last bit of a coefficient.
  **INFERRED**

Write sequence (Airoha `AirohaPeqMgr.UpdateAndSavePeqData`, as PairFree's `JblAirohaEq`):
1. `0E2B` sync UI data + peak (no answer awaited), then `0E03` live coefficients.
2. NV write `EF00` UI data, `EF10` UI ext data, `EF20` peak. Each goes to the other bud
   by relay first, then the connected bud.
3. Re-read the path/subset. NV write the coefficients to `F27C` (`F260` + 28, custom slot 0)
   and the subset with the new group added, then `09FD` save status. Both buds.
4. Select the custom group (module 0 set).

**FROM-APP** for the order and keys. This is the riskiest part, so railanc takes a full
backup of every key it touches first (`railanc restore`).

## 5. Open questions to settle on real earbuds

1. ~~Does SDP show the RACE UUID above, and on which RFCOMM channel?~~ Yes: ch 18 (and ch 3). HW-OK 2026-12-12
2. Does the chip name read say AB1562?
3. Do the battery role bytes say which bud is left and which is right?
4. Does the preset selection persist across power cycles? (That's the original complaint.)
5. Does the custom EQ write succeed end to end, and survive a power cycle?
6. Compare `railanc eq custom ... --dry-run` with a capture of the app writing the same
   gains (docs/CAPTURE.md). Identical bytes settle §4's INFERRED item.

## 6. Sources

- PairFree `docs/skullcandy/PROTOCOL.md` §§10–16 and its Kotlin code (commit 401e377, 2026-12-09).
- Skullcandy Rail ANC product help page (features: 3 presets + custom 5-band EQ,
  adjustable ANC / Stay-Aware, custom buttons, multipoint, Mimi personal sound).

## 7. Hardware results, 2026-12-12 (second run, RFCOMM channel 18)

| Command | Result |
|---|---|
| Chip name read | **HW-OK**: `AB1562E` |
| Battery `0CD6` | **HW-OK, different shape**: the response is status-only (`05 5B 03 00 D6 0C 00`). The level follows as an indication `05 5D 05 00 D6 0C 00 <role> <level>` (95 %). The relayed read does the same, wrapped in `0D01` indications |
| Case battery `000B` | answers `FF` with both buds out (not reporting) |
| Relay dst `0D00` | **HW-OK**: `00 00 05 0B 03 05`, partner = `05 0B` |
| Noise mode read (module 5) | **HW-OK**: `03` = ANC on |
| Strength read `0E06 0D` | answers `D4 FE C8 00 00 00 00 00 00 00 00 00`. As little endian, `-300` (-3.00 dB) then `200`; big endian (PairFree) gives -110 dB, out of range. **Byte order and the second value are open**, so the strength write stays disabled |
| PEQ audio path `F233` | `01 00 00 00 34 F2` (subset key F234) |
| PEQ subset `F234` | 4 groups: `02 00 [00 00 60 F2] [01 00 7A F2]`, `02 00 [00 00 61 F2] [01 00 7A F2]`, `01 00 [00 00 62 F2]`, `01 00 [00 00 7C F2]`. Presets 1-3 and custom slot 0 (F27C), which the app had already created |
| Preset select bass/podcast/music | **HW-OK**: status 0, read-back matches, voice prompt heard ("bass boost mode", "podcast mode", "music mode") |
| Custom EQ write (all -12 dB) | **HW-OK**: every step status 0 on both buds, read-back -12, sounds quieter |
| Coefficients | **HW-VERIFIED**: the flat curve the app had stored in F27C is byte for byte what `CustomEq([0]*5).realtime()` computes; both buds held identical copies |
| App's EF00/EF10/EF20 | rescale flag `00`, rate field `44100` (`44 AC 00 00`), EF20 = 8 bytes. railanc now writes the same |
| Buttons read `0007` | **HW-FAIL**: status-only response `05 5B 03 00 07 00 00`, no entries seen within ~50 ms. Next: wait for an indication, and probe NV keys F2D6/F2E7/F2EF (tools/hardware-test-2.sh) |
| Unsolicited | `05 5D 03 00 01 00 10` (voice control on) on every connect |

## 8. Hardware results, 2026-12-12 (third run)

| Command | Result |
|---|---|
| Battery via indication | **HW-OK**: 100 % / 100 % (`... D6 0C 00 00 64`) |
| EQ after the case (lid closed 15 s) | **HW-OK**: still custom -12, group 4. Persists across a case cycle |
| Noise off `00 0B 01` | **HW-OK**: response `00 0B 01 28 02 00`, read-back 0. Also an indication `05 5D 03 00 08 00 00` |
| Noise ANC `00 0A 03 00 01` | **HW-OK**: response status 0, read-back `03 00 00`, indication `08 00 01` |
| Stay-Aware `00 0A 04 04 01` (PairFree) | **HW-FAIL**: status `FF`. Indication `08 00 02` still came. Next: `railanc learn-aware` reads the filter/type the earbuds report when Stay-Aware is entered by triple tap |
| Indication `0008` | Seems to be the noise mode notification: 00 off, 01 ANC, 02 Stay-Aware (INFERRED) |
| Buttons read `0007` | **HW-FAIL**: status-only, no indication within 2 s. Writing the whole map without reading (as the app does) is next |
| NV F2D6 / F2E7 / F2EF | `04 08 08 08 10 08 0C 00` / `00` / empty. Not the button map (Airoha's generic gesture keys are not used here) |
| Reconnect right after close | EBUSY. railanc now retries for up to ~5 s |

## 9. Hardware results, 2026-12-12 (fourth run)

| Command | Result |
|---|---|
| Buttons write, whole map without a read: `05 5A 23 00 03 00 01` + 4 × 8-byte entries (left), same for right with side `02` | **HW-OK**: response `05 5B 03 00 03 00 00`; the user confirmed every gesture on both earbuds |
| Noise mode read while in Stay-Aware (entered by triple tap) | `09 00 00` (filter 9, type 0) |
| Stay-Aware `00 0A 09 00 01` (the values read back) | **HW-FAIL**: status `FF`, same as PairFree's `04 04`. The Rail ANC needs another command for Stay-Aware, probably one of Airoha's passthrough commands. A phone capture of the app switching to Stay-Aware would settle it. Not needed by the user, so it's left unsupported |

## 10. EQ mismatch between the earbuds, 2026-12-29 (phone log)

| Observation | Status |
|---|---|
| The connected earbud held and ran custom -12 while the other one was audibly louder without it. EQ copies are per earbud and can differ. How they came apart is unknown | seen by the user; the other earbud's memory was not read |
| Re-selecting the custom group (`00 09 00 00 04`) while the connected earbud holds the curve does not reveal or repair this | HW log |
| Changing the curve in the Skullcandy app and changing it back repaired it | HW-OK |
| The app stores the 250 Hz bandwidth as `50 6B` (rounded down), railanc as `51 6B`. Compare bands and gains, not every byte | HW log |
| Running-group read relayed to the other earbud (`01 09 00 00` inside `01 0D`) | HW-OK 2026-12-30: answered group 1 while the connected one ran group 4. Used for the log only |
| 2026-12-30: the other earbud ran Music (1), and all 185 bytes of its custom curve (`00 EF`) equalled the flat one in the 2026-12-12 recording (hw-status). The repair wrote both and they matched | HW log. So one earbud can go back to older or default settings; why is unknown. If it resets itself, that could also explain section 11 (INFERRED) |

## 11. Lost pairings (open, 2026-12-29)

The earbuds sometimes need pairing again, on an Android 17 phone and on a Fedora laptop alike, also after the
official reset. Both hosts losing it points at the earbuds. Working theory, **INFERRED**: each earbud keeps its own
pairing keys, as it does its EQ, and one copy goes stale; the host then fails when that earbud answers.

| What | Frame | Status |
|---|---|---|
| Pairing keys held | `05 5A 02 00 C0 0C` -> `<status> <count> <?>`, then per device 6 bytes address + 16 bytes key, 23 bytes apart | from race-toolkit; **refused by the Rail ANC** (status FF, both earbuds, 2026-12-30) |
| Own address | `05 5A 02 00 D5 0C` -> `<status> <role> <address x6>` | from race-toolkit; **refused** likewise |
| Firmware build | `05 5A 02 00 08 1E` -> text, zero-padded fields | works; both earbuds say `AB1562E_SDK_V3.0.1`, `2021/07/14 13:15:03` |

So the theory can't be checked by reading the keys; what is left is the hosts' own events.

Each is also relayed to the other earbud. The answers to the first two are secrets or addresses: `describe()` hides
them, and only salted fingerprints are kept. Never add a recording of them to `spec/`.

### Earbuds that go back to factory settings (seen 2026-12-23 to 2026-12-31)

One or both earbuds sometimes return to factory settings by themselves. RailANC never sends a reset. Signs, the same each
time: group 1 (Music) runs, EF00 holds the flat curve `FACTORY_EQ_UI` (`linux/railanc/device.py`) byte for byte, and
the button read answers with a status only. On 2026-12-31 Android also lost its pairing with such an earbud, three times
within two minutes. **INFERRED**: the pairing keys go with the rest, and pairing again with one earbud out leaves the other
with an old key. The cause is unknown (firmware, power loss, or a long touch on both sensors, the official reset gesture).

### What happens when the second earbud joins (seen 2026-12-31)

- The connected earbud announces it on an open control channel: indication `05 5D 08 00 00 0D 00 00 05 09 03 05`, the
  same payload as the answer to `0D00` with two earbuds. About 2 s later the new one still refused its buttons (FE).
- **They share data.** One second after the join, a freshly reset left earbud reported the right one's button map, which
  had not been sent to it.
- **INFERRED: they share the pairing key too.** With both reset, the phone asked to pair again and again while they were
  used one at a time. After the first join there were no more requests, for either earbud alone or both together.

### Factory reset and updates in the official app (read from Skull-iQ 3.1.2, 2026-12-31)

- **FROM-APP** Factory reset is key action `0x95`, sent as `05 5A 04 00 01 11 95 00` (command `1101` runs a key action).
  Actions share one numbering with the touch controls: `0x94`, which we write for triple tap, is the ANC / Stay-Aware
  switch. **RailANC never sends `1101` or action `0x95`. Never send it, not even as a test: it wipes the earbuds.**
- The app sends it only from its own factory-reset dialog, as far as its code shows.
- Updates: the app asks Bragi's server (the maker of the app) for a version, and offers an update whenever its release
  differs from the earbuds'. So "no update offered" most likely means the newest release is installed. The server
  answers only with the app's own access key, which we don't use.
