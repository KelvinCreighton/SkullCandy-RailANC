# railanc-linux

Control **Skullcandy Rail ANC** earbuds from a Linux terminal: EQ presets, your own
5-band EQ, noise cancelling on/off, and the touch controls. There's no phone and no
Skullcandy app involved. It can also put your preferred settings back automatically
every time the earbuds connect.

> **Status: tested on real Rail ANC earbuds** (see "What works" below). The protocol
> comes from published analysis of the official app's code, confirmed on hardware.
> The EQ maths matches Airoha's own library and the app's stored filters byte for byte.
> [docs/PROTOCOL.md](docs/PROTOCOL.md) records every command and its test result.

## How it works (short version)

The Rail ANC is built on an **Airoha AB1562** Bluetooth chip. The Skullcandy app
controls it with Airoha's **RACE** commands, sent over a Bluetooth Classic serial
channel (RFCOMM). The earbuds advertise that channel alongside their normal audio
profiles. This tool:

1. finds the paired earbuds and asks them (SDP) which channel is RACE,
2. opens that channel and sends the same commands the app sends.

Presets are just "select group N". A custom EQ is more involved: the app turns your
5 slider gains into digital filter coefficients with Airoha's maths library and
stores them in the earbuds' memory. `railanc/peq.py` is a port of that library.

It needs only Python 3.11+ and BlueZ, which Fedora already has. There's nothing to `pip install`.

## Setup (Fedora)

1. Pair the earbuds in **System Settings → Bluetooth** as usual and connect them.
2. Get this folder onto the laptop (git clone or copy it), then in a terminal:

   ```sh
   cd railanc-linux
   ./install.sh          # adds the 'railanc' command for your user, no sudo
   railanc setup         # finds the earbuds and their control channel
   railanc status        # reads battery / noise mode / EQ / buttons (read-only)
   ```

   If `railanc` isn't found yet, use `./railanc.py` instead (or log out and in again).

## Everyday use

```sh
railanc status                        # what the earbuds are set to now
railanc eq music | bass | podcast     # pick a preset
railanc eq custom 4 2 0 1 3           # your own EQ: 60, 250, 1k, 4k, 12k Hz in dB (-12..12)
railanc eq custom 4 2 0 1 3 --dry-run # show what would be written, send nothing
railanc noise anc                     # noise cancelling
railanc noise off
railanc buttons left single=volume_down double=play_pause hold=track_back
                                      # set touch gestures (one earbud at a time)

```

## Your own settings, restored with one command

1. Set the earbuds the way you like them, either with the commands above or in the phone app.
2. Run `railanc snapshot`. It reads the settings back from the earbuds and saves them
   to `~/.config/railanc/profile.toml` (see `profile.example.toml`).
3. Whenever the earbuds forget, run `railanc apply`.

To have it happen by itself whenever the earbuds connect:

```sh
./tools/install-autostart.sh        # one time; turn off again with --uninstall
```

This copies `profiles/my-settings.toml` to `~/.config/railanc/profile.toml` and installs a
systemd **user** service (`railanc-watch`). The service starts at login, listens for
BlueZ's "connected" signal, waits 5 seconds, then applies the profile, retrying up to 3
times. If the earbuds already hold your EQ, nothing is rewritten (or the stored curve is
just re-selected). The buttons are always rewritten, because the earbuds can't report them.
Watch it work with `journalctl --user -u railanc-watch -f`.

## What works on real earbuds (tested 2026-12-12)

| Feature | Status |
|---|---|
| Status read (chip, battery, noise mode, EQ) | works |
| EQ presets (music, bass, podcast) | works (voice prompt confirms) |
| Custom 5-band EQ | works; survives the case; coefficients identical to the app's |
| Touch controls | works (written whole; the earbuds can't report them back) |
| Noise cancelling on / off | works |
| Stay-Aware | **not working**: the earbuds refuse the commands tried so far |
| Noise strength | read only; writing is disabled until its format is confirmed |

## Safety

- `status`, `services`, `snapshot` and `decode` only read.
- Presets, noise mode, strength and buttons are the same small commands the app sends.
- A custom EQ writes to the earbuds' settings memory, like the app does. Before every
  custom EQ write the tool saves a backup to `~/.local/state/railanc/backups/`, and
  `railanc restore <file>` puts it back. Picking a preset (here or in the app) also
  switches away from the custom EQ.
- Nothing here touches firmware, pairing or factory reset.
- Every session is logged to `~/.local/state/railanc/logs/` (each frame sent and received).
  Add `-v` to see them live.

## If something doesn't work

- `railanc services` lists every Bluetooth service the earbuds advertise. If none is
  marked as the RACE control channel, share that list.
- `railanc -v status` prints the raw conversation.
- To compare against the official app, record what the phone sends
  ([docs/CAPTURE.md](docs/CAPTURE.md)) and run `railanc decode btsnoop_hci.log`.

## Project layout

```
railanc/
  cli.py        commands
  device.py     what the app does with the Rail ANC (presets, custom EQ, noise, buttons)
  peq.py        Airoha's EQ coefficient maths (port)
  race.py       RACE frame format and command ids
  transport.py  Bluetooth: find device, SDP service discovery, RFCOMM session
  btsnoop.py    reads Android Bluetooth captures
tools/          hardware-test.sh: guided first test on real earbuds
profiles/       my-settings.toml: your preferred settings
tests/          unit tests, simulated earbuds, Airoha library test vectors
docs/           protocol notes and capture guide
contrib/        systemd user service for auto-apply
```

Run the tests with `python3 -m unittest discover -s tests` (about a minute;
`RAILANC_FAST_TESTS=1` for a quick run).

## Credits and licence

The protocol knowledge and the EQ maths come from
[PairFree](https://github.com/Omega-Destroyer/PairFree) by Omega-Destroyer and
contributors. They did the static analysis of the Skullcandy app and Airoha's SDK.
Parts of this project are Python ports of PairFree's Kotlin code, so this project is
licensed under the **GNU GPL v3** like PairFree (see `LICENSE`). Also see
[skullcandy-bragi-re](https://github.com/MosheWelcher/skullcandy-bragi-re) for the
Crusher ANC 2.

Not affiliated with Skullcandy or Airoha.
