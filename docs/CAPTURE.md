# Capturing what the official app sends (Android)

Use this to check railanc against the real app, or to investigate a feature railanc doesn't have yet.

1. Enable **Developer options**: Settings → About phone → tap *Build number* 7 times.
2. Settings → System → Developer options → **Enable Bluetooth HCI snoop log** → *Enabled*.
3. Turn Bluetooth off and on again so logging starts.
4. Open the Skullcandy app with the earbuds connected. Change **one thing at a time**
   and wait ~5 seconds between changes. For example:
   - EQ: Music → Bass Boost → Podcast → Music
   - Custom EQ: set the sliders to known values (say 4, 2, 0, 1, 3) and write them down
   - ANC on, Stay-Aware on, off; move the strength slider to 0 % and to 100 %
5. Developer options → **Take bug report** (a full report). Share the zip to your laptop.
6. Inside the zip, the capture is `FS/data/misc/bluetooth/logs/btsnoop_hci.log`
   (some phones: `btsnooz_hci.log`, or under `bugreport-*/`).
7. Put it in `captures/` (git-ignored) and run:

   ```sh
   linux/railanc.py decode linux/captures/btsnoop_hci.log
   ```

   This lists every RACE frame with a timestamp and a direction (phone → buds / buds → phone).

8. For a custom EQ, compare with `linux/railanc.py eq custom 4 2 0 1 3 --dry-run`. The
   `0E03` live frame and the NV writes should match.

Turn the snoop log off again afterwards. It records all your Bluetooth traffic.

On GrapheneOS the steps are the same. If no log appears, set the snoop log to *Enabled*
(not *Filtered*) and reboot the phone once.
