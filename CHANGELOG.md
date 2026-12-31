# Changelog

Entries are tagged **[protocol]** (affects what is sent to the earbuds, so both versions),
**[linux]** or **[android]**. Versions are tagged separately: `linux-vX.Y.Z`, `android-vX.Y.Z`.

## Unreleased

- [linux] 0.1.6: `railanc memory` saves everything in the earbuds' memory and reports what changed since the last time, to
  find out what a reset does. It only reads; possible pairing keys stay on the computer. Not yet run on real earbuds.
- [protocol] Confirmed on real earbuds (2026-12-31): a reset earbud used alone gets its settings back.
- [android] 0.1.8, [linux] 0.1.5: a second earbud that joins within 30 seconds gets its settings at once: the earbuds
  announce it. The checks after 1, 5 and 15 minutes stay for later joins.
- [android] After a reset, the app says how to avoid repeated pairing requests. A dropped connection is no longer
  reported as "busy".
- [protocol] One earbud in use: it now gets the whole profile. Before, a custom EQ needed both, and that failure
  skipped the touch controls too, so an earbud that had lost its settings got nothing. Not yet confirmed on real earbuds.
- [protocol] A failed step no longer stops the rest of an apply. The earbud that isn't in use is not a failure.
- [protocol] An earbud found back on factory settings is recognized, put right and noted in the pairing diary.
- [protocol] Fewer writes to the earbuds' memory: touch controls that both earbuds already have are not sent again.
- [android] 0.1.7, [linux] 0.1.4: reconnecting within 20 seconds no longer skips the apply; a second earbud that joins
  later gets its settings too (looked for 1, 5 and 15 minutes after an apply that reached only one).
- [android] No more alerts: results, problems and resets are shown in the app and on the tile only, and the app no longer
  asks for the notification permission. Error names in the log are readable.
- [android] 0.1.6: no notification when settings were only partly applied because one earbud is in use; the app still
  shows it.
- [android] 0.1.5: auto-apply no longer needs the companion link: Android's connect event already allows it, and
  RailANC's own check was what stopped it once Android had dropped the link. If Android does refuse, a warning offers
  **Link to earbuds**, and every step of linking is in the log. Not yet confirmed on the phone.
- [protocol] The both-earbud EQ repair worked on the real earbuds (2026-12-30): one was on Music, and was put right.
- [protocol] First pairing check on the real earbuds: both refuse to list their pairing keys and address (status FF).
  The firmware text's fields are now kept apart.
- [android] 0.1.4: Fixed: the pairing diary's wait after a connect held back Android's next Bluetooth messages by up
  to 8 seconds, so disconnects and encryption were noticed late.
- [linux] 0.1.3: the firmware text above.
- [protocol] A pairing check, to find out why the earbuds need pairing again: both earbuds are asked which pairing
  keys they hold (0CC0), their address (0CD5) and firmware (1E08). Keys and addresses are never logged, only salted
  fingerprints. Read-only. Not yet tried on the real earbuds.
- [linux] 0.1.2: `railanc pairing` writes a report to share; `watch` keeps a pairing diary.
- [android] 0.1.3: Share log now holds a pairing diary: missing keys, pairing requests and changes, encryption, and
  what each earbud remembers.
- [protocol] Fixed: one earbud could keep a different EQ (and be louder) while every apply said "already in
  place", because only the connected earbud was read. Both earbuds' EQ is now checked before and after
  (bands and filter coefficients), and rewritten if either is wrong. Not yet tried on the real earbuds.
- [linux] 0.1.1: `railanc apply --force`; `apply` now fails (and `watch` retries) when something wasn't applied.
- [android] 0.1.2: **Force re-apply**; a warning, a notification and **Link again** when Android has dropped the
  companion link; a failed apply says what failed.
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
