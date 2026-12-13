# Changelog

Entries are tagged **[protocol]** (affects what is sent to the earbuds, so both versions),
**[linux]** or **[android]**. Versions are tagged separately: `linux-vX.Y.Z`, `android-vX.Y.Z`.

## Unreleased

- [repo] Reorganised into `docs/`, `spec/` (shared profiles and test vectors), `linux/` and `android/`.
- [protocol] Shared test vectors: 7 conversations recorded from the real earbuds, 5 simulated ones
  (a full profile apply, a re-apply, a preset, a re-select, a status read), and single frames.
- [linux] The profile apply moved from `cli.py` into `railanc/profile.py`, so it mirrors the Android app;
  profiles are now checked before anything is sent.
- [android] 0.1.1: first test on the phone passed (Apply now: EQ already in place, both key maps written, status).
  Reading a key map no longer waits 0.7 s for a follow-up when the answer already holds the map (both versions);
  the companion link is noted once. The phone recording is a new shared test (hw-phone-apply).
- [android] First version of the app (0.1.0): status, EQ presets and custom EQ, touch controls, noise on/off,
  auto-apply on connect (companion device + a short foreground service), Quick Settings tile, profile
  import/export, Share log, and an on-phone EQ maths self-check. Android 13+. Not yet tested on the earbuds.

## linux-v0.1.0 (2026-12-12)

- [linux] First release: status, EQ presets, custom EQ, buttons, noise on/off, snapshot/apply, and the
  `railanc-watch` auto-apply service. Tested on real earbuds.
