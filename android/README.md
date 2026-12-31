# RailANC for Android

An app that sets your **Skullcandy Rail ANC** earbuds' EQ and touch controls, and puts them back
**automatically every time the earbuds connect**. It replaces the Skullcandy app for everyday use:
no account, no internet (it doesn't even have the internet permission), and it is idle except for a
few seconds after the earbuds connect.

Android 13 or newer. Made for and tested on a Pixel 8a with GrapheneOS.

## What's on the screen

1. **Earbuds**: connected or not, the battery of each earbud (and of the case, when it reports), and
   the result of the last apply, with **Retry** if it failed. **Busy** means another app (almost always
   the Skullcandy app) is holding the earbuds' control channel.
2. **Apply my settings**: the **Whenever the earbuds connect** switch, **Apply now**, and **Force
   re-apply**, which rewrites a custom EQ on both earbuds even if it looks right (use it if one earbud
   sounds different). If Android ever blocks an automatic apply, a warning and **Link to earbuds**
   appear here.
3. **Sound (EQ)**: Music, Bass, Podcast or Custom, with five sliders (60 Hz to 12 kHz, -12 to +12 dB)
   and **Flat**.
4. **Touch controls**: single, double and triple tap and press-and-hold, for each earbud.
5. **Noise**: noise cancelling on/off, a quick switch that isn't part of your settings. Stay-Aware isn't
   supported yet: the earbuds refuse the commands tried so far.
6. **Import / Export** your settings as a file (the same `.toml` format as the Linux version),
   **Share log** (for bug reports) and **About**.

Changes are saved straight away and sent straight away when the earbuds are connected.

There's also a **Quick Settings tile**, "Earbud settings": one tap applies your settings. Add it by
pulling down Quick Settings, tapping the pencil (edit), and dragging it in.

## Installing

Build it, or take the APK from wherever it was built (`app/build/outputs/apk/release/app-release.apk`).
Then either:

- **USB or wireless debugging** (as with HeliBoard): `./install.sh` builds and installs on the phone
  `adb` sees, or `adb install -r app-release.apk`.
- **Copy the APK to the phone** and open it in Files. GrapheneOS asks once whether Files may install apps.

## First run

1. Open RailANC and allow **Nearby devices** (to talk to the paired earbuds).
2. Under **Choose your starting settings**, pick a built-in profile (or Factory defaults), then adjust
   anything you like.
3. Tap **Apply now** and check the result.
4. Turn on **Whenever the earbuds connect**. That's all: Android's own "device connected"
   event lets RailANC run for a moment, also while it is closed.

## When does it run? (battery)

- **Nothing runs in the background.** RailANC isn't in memory while you use your phone.
- When the earbuds connect, Android wakes RailANC. It waits 5 seconds for the audio link to settle,
  opens the earbuds' control channel, sends your settings (about 2 seconds; if both earbuds
  already hold them, nothing is written), closes the channel and exits.
- With one earbud in use, that one gets your settings. If the second one joins within 30 seconds,
  RailANC hears it and gives it the same; after that it looks again 1, 5 and 15 minutes later. While it
  listens, the Skullcandy app can't connect; opening RailANC's own screen ends the listening.
- It sends no alerts: the result is on the app's screen and on the tile.
- With Bluetooth off, or the earbuds not connecting, it never runs.
- Leave RailANC's battery setting on **Optimized** (the default). **Restricted** stops Android from
  starting it when the earbuds connect.

## Living with the Skullcandy app

Only one app at a time can use the earbuds' control channel. If the Skullcandy app is open (or running
in the background) when the earbuds connect, RailANC gets **Busy**: it retries 3 times, 5 seconds
apart, then leaves a "Busy" line with **Retry** in the app. If that happens often, open
**Settings → Apps → Skullcandy** and set **Battery** to *Restricted*, or turn off its *Nearby devices*
permission. That keeps it asleep until you need it again (then allow it again).

## If something goes wrong

**"Your left earbud had reset to factory settings"**: earbuds sometimes do this by themselves, and we don't know why yet.
RailANC has put the settings back, but a reset earbud has probably forgotten its pairings too. Pair once if asked, then
take **both** earbuds out and keep them connected for about 10 seconds: they share the pairing when they join.
Using a reset earbud alone before that can bring a new pairing request at every swap.

Tap **Share log** and send the file. It holds the frames exchanged with the earbuds, in the same
format as the Linux version's logs (no Bluetooth addresses), your current settings, and a pairing diary
(when the earbuds were paired, connected or refused; pairing keys appear only as short fingerprints). About shows
an *EQ maths self-check*: this phone must compute the custom-EQ filters exactly like the Linux
version, and it says so.

## How it's built

- `core/` is the protocol in plain Kotlin, with no Android parts. It mirrors `linux/railanc/` layer
  by layer and passes the same shared tests in `../spec/` (`./gradlew :core:test`).
- `app/` is the Android part: `BtLink.kt` (the Bluetooth serial channel), `Earbuds.kt` (one
  conversation at a time, shared by everything), `ConnectReceiver.kt` + `ApplyService.kt`
  (auto-apply), `ApplyTileService.kt` (the tile), `CompanionLink.kt`, and `ui/` (the screen).

See [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

```sh
./gradlew :core:test            # shared protocol tests
./gradlew :app:assembleRelease  # the APK
./gradlew :app:lintRelease      # Android's checks
```

**Signing.** Release builds are signed with a key kept **outside** the repository:
`../../keystore/keystore.properties` next to the checkout, or the file named by
`RAILANC_KEYSTORE_PROPS`. Keep that key safe. Android only installs an update over an existing
install if it's signed with the same key. Without it, the build uses this computer's debug key.
