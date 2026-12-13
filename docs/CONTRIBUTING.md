# Contributing

Read [ARCHITECTURE.md](ARCHITECTURE.md) first. The main rule: **the Linux and Android
versions must send the same bytes.** The shared data in `spec/` enforces it.

## Running the tests

```sh
cd linux && python3 -m unittest discover -s tests        # about a minute; RAILANC_FAST_TESTS=1 for a quick run
cd android && ./gradlew :core:test                        # the shared protocol tests, no phone needed
cd android && ./gradlew :app:lintRelease :app:assembleRelease   # Android's checks, and the APK
```

GitHub runs all of these on every push (`.github/workflows/tests.yml`).

## Changing or adding a command

1. **Write it down first** in [PROTOCOL.md](PROTOCOL.md): the frame, where the knowledge
   comes from, and its status (FROM-APP, INFERRED, HW-OK, HW-FAIL).
2. **Change the Python version** (`linux/railanc/`), and add a step to
   `spec/vectors/conversations/index.json` if it is a new kind of action.
3. **Regenerate the vectors:** `python3 linux/tools/make_vectors.py`. Look at the diff of
   `spec/vectors/`: it shows exactly which bytes changed.
4. **Change the Kotlin version** (`android/core/`) until `./gradlew :core:test` passes again.
5. **Try it on real earbuds**, then record the result in PROTOCOL.md. A session log of the
   working command can be added as a new `spec/vectors/conversations/hw-*.txt` (with an
   entry in `index.json`), so both versions keep matching the real thing.

Never edit `hw-*.txt` by hand except to cut a log down to the part being tested. They are
the only ground truth from real hardware.

## Releases

Each version has its own tags: `linux-vX.Y.Z` and `android-vX.Y.Z`. Note every change in
[CHANGELOG.md](../CHANGELOG.md) under `[protocol]`, `[linux]` or `[android]`.

The Android app is signed with a key kept **outside** the repository (see
[android/README.md](../android/README.md)). Without that same key, a new APK can't be
installed over an old one.

## Privacy

Recordings can contain Bluetooth addresses. The ones in `spec/` only hold RACE frames,
and phone captures (`linux/captures/`) and test reports are git-ignored. Check before
committing any new log.
