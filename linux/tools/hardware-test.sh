#!/bin/bash
# First test on real Rail ANC earbuds. Run from the project folder:  ./tools/hardware-test.sh
# Goes step by step, asks before anything that changes the earbuds, and saves
# everything to one report file to send back.
cd "$(dirname "$0")/.." || exit 1
R="test-report-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$R"
RA="python3 ./railanc.py -v"

step() {  # step <name> <command...>
    local name=$1; shift
    echo; echo "=== $name: $*"
    { echo "\$ $*"; "$@"; echo "exit code: $?"; } 2>&1 | tee "$R/$name.txt"
}
ask() { read -r -p "$1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]; }

{ uname -a; cat /etc/os-release | head -3; python3 --version; bluetoothctl --version
  python3 -c 'import socket; print("AF_BLUETOOTH ok", socket.AF_BLUETOOTH)'; } > "$R/system.txt" 2>&1
bluetoothctl devices > "$R/devices.txt" 2>&1

echo "Before starting: earbuds out of the case, in your ears, connected to this laptop."
echo "(Disconnect them from your phone if you can, so nothing else talks to them.)"
read -r -p "Press Enter when ready..."

# 1. read-only
step 01-setup    $RA setup || true
step 02-services $RA services
step 03-status   $RA status
if ! grep -q "exit code: 0" "$R/03-status.txt"; then
    echo; echo "Reading the earbuds failed, so the tests that change things are skipped."
    SKIP=1
else
    step 04-snapshot $RA snapshot --profile "$R/original-settings.toml"
    echo "(Your original settings are saved in $R/original-settings.toml)"
fi

# 2. small, safe changes: presets (no memory writes) — listen for the voice prompt
if [ -z "$SKIP" ] && ask "Step 5: switch EQ presets (bass, then podcast, then music). OK?"; then
    step 05a-eq-bass    $RA eq bass;    read -r -p "Did you hear a change or a voice prompt? (type what you noticed) " n; echo "$n" > "$R/05a-notes.txt"
    step 05b-eq-podcast $RA eq podcast; read -r -p "Noticed? " n; echo "$n" > "$R/05b-notes.txt"
    step 05c-eq-music   $RA eq music;   read -r -p "Noticed? " n; echo "$n" > "$R/05c-notes.txt"
fi

# 3. your buttons
if [ -z "$SKIP" ] && ask "Step 6: set your touch controls (left: vol down / play-pause / previous, right: vol up / play-pause / next). OK?"; then
    step 06a-left-single  $RA button left single volume_down
    step 06b-left-double  $RA button left double play_pause
    step 06c-left-hold    $RA button left hold track_back
    step 06d-right-single $RA button right single volume_up
    step 06e-right-double $RA button right double play_pause
    step 06f-right-hold   $RA button right hold track_forward
    read -r -p "Try each tap on each earbud now. What worked / didn't? " n; echo "$n" > "$R/06-notes.txt"
fi

# 4. custom EQ (writes to the earbuds' memory, backup taken first)
if [ -z "$SKIP" ] && ask "Step 7: write your custom EQ (all bands -12 dB). A backup is taken first. OK?"; then
    step 07-eq-custom $RA eq custom -12 -12 -12 -12 -12 --yes
    read -r -p "How does it sound (quieter/thinner)? Anything odd? " n; echo "$n" > "$R/07-notes.txt"
fi

step 08-status-after $RA status

cp -r ~/.local/state/railanc/logs "$R/logs" 2>/dev/null
cp -r ~/.local/state/railanc/backups "$R/backups" 2>/dev/null
cp ~/.config/railanc/config.toml "$R/" 2>/dev/null
tar czf "$R.tar.gz" "$R"
echo
echo "All done. Report: $(pwd)/$R.tar.gz"
echo "Send it back with:  scp $R.tar.gz root@192.168.1.69:/root/projects/railanc/railanc-linux/captures/"
