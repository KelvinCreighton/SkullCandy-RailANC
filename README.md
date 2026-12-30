# SkullCandy-RailANC

Free, open-source control of **Skullcandy Rail ANC** earbuds (model S2IPW), without the
official app. You set your EQ and touch controls once, and they're put back
**automatically every time the earbuds connect**, so they never stay "forgotten".

It comes in two versions that speak the same protocol:

| | What it is | Auto-apply on connect | Folder |
|---|---|---|---|
| **Linux** | a terminal command (`railanc`) plus a small background service | systemd user service | [`linux/`](linux/README.md) |
| **Android** | an app with one settings screen, a notification and a Quick Settings tile | Android's connect event plus a short foreground service | [`android/`](android/README.md) |

No account, no internet, no tracking. The Android app doesn't even have the internet permission.

## What works (tested on real earbuds)

Both versions have been used with real Rail ANC earbuds: Linux since 2026-12-12, the Android app since
2026-12-13 (Pixel 8a, GrapheneOS). They send byte-for-byte the same commands, checked by the shared tests.
"Not confirmed" below means the Android app has it, but we have no record of a test with the earbuds.

| Feature | Linux | Android |
|---|---|---|
| Battery (both earbuds; the case when it reports) | works | works |
| EQ presets: Music, Bass, Podcast | works | built, not confirmed |
| Custom 5-band EQ (60 Hz to 12 kHz, -12 to +12 dB) | works; survives the case | works; checked on both earbuds |
| Touch controls (single, double, triple tap and hold, per earbud) | works | works |
| Noise cancelling on / off | works | built, not confirmed |
| Stay-Aware | **not working**: the earbuds refuse the commands tried so far | same |
| Noise cancelling strength | read only | not shown |
| Apply your settings on every connect | works (systemd service) | works (companion link until 0.1.4; without it since 0.1.5, not confirmed) |
| One-tap apply | `railanc apply` | Quick Settings tile |

## How it works, in one paragraph

The Rail ANC runs on an **Airoha AB1562** chip. The Skullcandy app controls it with
Airoha's **RACE** commands over a Bluetooth Classic serial channel (RFCOMM). This project
sends the same commands. Presets are a one-line "select group N". A custom EQ is more
involved: the app turns your 5 slider positions into digital filter coefficients with
Airoha's maths library, then stores them in both earbuds. We ported that library, and its
output matches the real one byte for byte. Every command and its test result is in
[docs/PROTOCOL.md](docs/PROTOCOL.md).

## How the repository is organised

```
docs/      how it works: PROTOCOL.md (the source of truth), ARCHITECTURE.md, CONTRIBUTING.md, CAPTURE.md
spec/      shared by both versions; data only, no code
  profiles/  settings files (TOML), read by both versions
  vectors/   expected bytes and whole recorded conversations; both test suites must reproduce them
linux/     the Python version (terminal + systemd service)
android/   the Kotlin version (app); android/core is plain Kotlin and mirrors linux/railanc
```

Both versions are separate implementations of the same protocol, held together by
`spec/vectors/`: if one changes what it sends and the other doesn't, the other's tests fail.
GitHub runs both test suites on every push. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
shows which file does what in each language, and
[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) says how to change a command safely.

## Safety

These are the same commands the official app sends. Nothing touches firmware, pairing or
factory reset. Before a custom EQ is written, the EQ memory of both earbuds is backed up.
Every conversation with the earbuds is logged (on Android: **Share log**), so problems can be
diagnosed.

## Credits and licence

The protocol knowledge and the EQ maths come from
[PairFree](https://github.com/Omega-Destroyer/PairFree) by Omega-Destroyer and
contributors, who did the static analysis of the Skullcandy app and Airoha's SDK. Parts of
this project are ports of PairFree's code, so it is licensed under the **GNU GPL v3** like
PairFree (see [LICENSE](LICENSE)). Also see
[skullcandy-bragi-re](https://github.com/MosheWelcher/skullcandy-bragi-re).

Not affiliated with Skullcandy or Airoha. "Skullcandy" and "Rail" are their owners' trademarks,
used here only to say which earbuds this works with.
