# railanc for Linux

The terminal version: control **Skullcandy Rail ANC** earbuds from a Linux laptop
(tested on Fedora KDE). EQ presets, your own 5-band EQ, noise cancelling on/off and the
touch controls, plus a background service that puts your settings back every time the
earbuds connect. See the [project README](../README.md) for the overview and the
Android app.

It needs only Python 3.11+ and BlueZ, which Fedora already has. There's nothing to `pip install`.

## Setup (Fedora)

1. Pair the earbuds in **System Settings → Bluetooth** as usual and connect them.
2. Get this folder onto the laptop (git clone or copy it), then in a terminal:

   ```sh
   cd SkullCandy-RailANC/linux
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
   to `~/.config/railanc/profile.toml` (see `../spec/profiles/example.toml`).
3. Whenever the earbuds forget, run `railanc apply`. If one earbud sounds different from the other,
   `railanc apply --force` rewrites a custom EQ on both.
4. If the earbuds need pairing again, run `railanc pairing` once they are back and share the report it writes.
   After pairing, keep **both** earbuds out and connected for about 10 seconds, so that they share the pairing.
5. To find out what a reset changes: with both earbuds out and connected, run `railanc memory --label healthy` once
   (the first run takes half an hour or more, later ones about a minute), and `railanc memory --label "after a reset"`
   when it has happened again. It only reads. Share `memory-report.txt`, never the snapshots themselves: they may
   hold pairing keys.

To have it happen by itself whenever the earbuds connect:

```sh
./tools/install-autostart.sh        # one time; turn off again with --uninstall
```

This copies `../spec/profiles/my-settings.toml` to `~/.config/railanc/profile.toml` and installs a
systemd **user** service (`railanc-watch`). The service starts at login, listens for
BlueZ's "connected" signal, waits 5 seconds, then applies the profile, retrying up to 3
times. If the earbuds already hold your settings, nothing is rewritten (or the stored curve is
just re-selected). With one earbud in use, that one gets the settings; if the second one joins
within 30 seconds the service hears it and gives it the same, and it looks again 1, 5 and 15 minutes later.
While it listens, other `railanc` commands may report a busy channel.
Watch it work with `journalctl --user -u railanc-watch -f`.

## What works on real earbuds (tested 2026-12-12)

| Feature | Status |
|---|---|
| Status read (chip, battery, noise mode, EQ) | works |
| EQ presets (music, bass, podcast) | works (voice prompt confirms) |
| Custom 5-band EQ | works; survives the case; coefficients identical to the app's |
| Touch controls | works (written whole) |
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
  ([docs/CAPTURE.md](../docs/CAPTURE.md)) and run `railanc decode btsnoop_hci.log`.

## Layout of this folder

```
railanc/
  race.py       RACE frame format and command ids
  peq.py        Airoha's EQ coefficient maths (port)
  device.py     what the app does with the Rail ANC (presets, custom EQ, noise, buttons)
  profile.py    checking a profile and applying it (same order as the Android app)
  transport.py  Bluetooth: find device, SDP service discovery, RFCOMM session
  cli.py        the terminal commands, and 'watch' for auto-apply
  btsnoop.py    reads Android Bluetooth captures
tests/          unit tests; fake_earbuds.py simulates the real earbuds
tools/          install-autostart.sh, make_vectors.py, the guided hardware tests
contrib/        systemd user service for auto-apply
captures/       (git-ignored) phone captures while investigating
```

The settings files live in [`../spec/profiles/`](../spec/profiles) because the Android app
reads the same format.

Run the tests from this folder with `python3 -m unittest discover -s tests` (about a minute;
`RAILANC_FAST_TESTS=1` for a quick run). They include the shared conversations in
[`../spec/vectors/`](../spec/vectors), which the Android version must pass too.

