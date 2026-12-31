# Architecture

This project controls one product (the Skullcandy Rail ANC) from two platforms. The protocol
logic is written twice, in Python for Linux and in Kotlin for Android, and kept identical by
shared test data in `spec/`. This page explains the pieces and how they fit.

## The layers

Each version is built from the same layers, with matching names. Knowing one version means
knowing the other.

| Layer | What it does | Linux (`linux/railanc/`) | Android (`android/`) |
|---|---|---|---|
| Frames | Builds and reads RACE frames (`05 5A len id payload`) | `race.py` | `core/.../Race.kt` |
| EQ maths | Turns 5 slider gains into Airoha filter coefficients | `peq.py` | `core/.../Peq.kt` |
| Device | Commands: battery, presets, custom EQ, buttons, noise | `device.py` | `core/.../RailAnc.kt` |
| Profile | Checks a settings file and applies it, in a fixed order | `profile.py` | `core/.../Profile.kt` |
| Session | Request/answer matching, relays to the other earbud | `transport.py` (`RaceSession`) | `core/.../Session.kt` |
| Connection | Opens the Bluetooth serial channel | `transport.py` (BlueZ socket, SDP) | `app/.../BtLink.kt` (Android Bluetooth) |
| Auto-apply | Runs when the earbuds connect | `cli.py watch` + systemd service | `app/.../ConnectReceiver.kt` + `ApplyService.kt` |
| Interface | What the person sees | `cli.py` (terminal commands) | `app/.../ui/` (one screen, tile) |

The first five layers are the same logic in both languages. Only the last three are
platform-specific. `android/core` is a plain Kotlin library with no Android parts, so its
tests run on any computer, like the Python tests.

## Shared data: `spec/`

`spec/` holds no code, only data both versions are tested against:

- **`spec/profiles/*.toml`**: settings files. Both versions read this format (see
  `spec/profiles/example.toml`). Android imports and exports the same files.
- **`spec/vectors/peq.json`**: input and output of Airoha's real EQ library (from PairFree),
  which both EQ ports must match exactly.
- **`spec/vectors/frames.json`**: single frames and payloads (custom EQ for several curves,
  button maps, noise commands, simple reads).
- **`spec/vectors/conversations/`**: whole conversations with the earbuds, one frame per
  line (`TX` sent, `RX` received). `index.json` lists them, with the steps to run and the
  expected results. Both test suites replay each one through their real session code: they
  must send exactly the TX lines, in order, and reach the expected values.
  - `hw-*.txt` were **recorded from the real earbuds** and are never regenerated.
  - `sim-*.txt` come from the simulator (`linux/tests/fake_earbuds.py`). It starts from what
    the real earbuds held and answers the way they do. `linux/tools/make_vectors.py` writes
    these files and `frames.json`.

**Why two implementations instead of one?** Running the Python code inside the Android app
(e.g. with Chaquopy) would add about 20 MB and slow down waking up on connect, and bugs
would cross two languages. The shared logic is small (about 1,500 lines), and `spec/` makes
sure the two copies can't drift apart unnoticed.

## What happens on connect

Linux: the `railanc-watch` user service listens to BlueZ's D-Bus "Connected" signal for the
earbuds, waits 5 seconds, then runs the profile apply (up to 3 tries).

Android: nothing runs in the background. A manifest receiver for Android's
`ACL_CONNECTED` broadcast wakes the app when any Bluetooth device connects; if it's the
chosen Rail ANC, it starts a short foreground service,
which waits a few seconds, applies the profile and stops. Android's Bluetooth app sends that
broadcast with a short permission to start a foreground service (`Util.getTempBroadcastOptions`,
read in the Android 17 source). If Android refuses anyway, the app says so and offers the
*companion device* link, which allows it too. With Bluetooth off, nothing ever runs.

After an apply that reached one earbud only, both keep the channel open for 30 seconds to hear the second one join
(`cmd_watch` / `Earbuds.serveSecondEarbud`), then look again 1, 5 and 15 minutes later (`SecondEarbudJob`). They don't
listen longer, because only one app can hold the channel. Neither version sends alerts.

Both versions apply a profile the same way (`profile.py` / `Profile.kt`):

1. **EQ.** Each earbud keeps its own copy, so both are read (bands, filter coefficients, EQ
   list). If both hold this custom curve and it is running, nothing is written. If it is stored
   on both but not selected, it is re-selected. Otherwise the EQ memory is backed up, the curve is
   written to both and checked again. *Force* always writes. A preset is just selected.
   With one earbud in use, only that one is checked and written.
2. **Noise mode**, if the profile names one.
3. **Buttons**, one whole-map write per earbud. Skipped only when this map was last sent with both
   in use, the earbuds report it, and the EQ of both was in order: an earbud that has been reset
   shows in its EQ, not in the button report, which comes from the connected earbud.

A failed step is reported and the rest still tried. The side that isn't in use refuses its buttons
with status FE; when the other side accepted them, that is not a failure.

## The earbuds' quirks, handled in the session layer

- Many reads answer with a status-only response, followed by an **indication** that carries
  the data (battery, buttons).
- The second earbud is reached through the first: a **relay** frame wraps the inner command,
  and the answer comes back wrapped in a relay indication.
- Only one app can hold the control channel at a time. If the official app is connected,
  opening fails ("busy") and is retried.

## Where things are logged

- Linux: every session in `~/.local/state/railanc/logs/`; the service in
  `journalctl --user -u railanc-watch`.
- Android: the app keeps the last sessions in its private storage. **Share log** sends
  them (same `TX`/`RX` line format as the conversations, so a log can become a new `hw-*`
  vector).
