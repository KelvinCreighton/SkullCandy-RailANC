#!/bin/bash
# Second test on real Rail ANC earbuds (after the 2026-12-12 run).  ./tools/hardware-test-2.sh
# Checks the battery/button fixes, reads the button memory (read-only), tries the noise modes,
# and checks whether the EQ survives the earbuds going back into the case.
cd "$(dirname "$0")/.." || exit 1
R="test2-report-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$R"
RA="python3 ./railanc.py -v"
step() { local name=$1; shift; echo; echo "=== $name: $*"; { echo "\$ $*"; "$@"; echo "exit code: $?"; } 2>&1 | tee "$R/$name.txt"; }
ask() { read -r -p "$1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]; }
note() { read -r -p "$2 " n; echo "$n" > "$R/$1-notes.txt"; }

echo "Earbuds out of the case, in your ears, connected to this laptop (not to the phone)."
read -r -p "Press Enter when ready..."

step 01-status $RA status

# read-only probes of the button memory
step 02a-buttons-left-raw  $RA raw 05 5A 03 00 07 00 01 --wait 3
step 02b-buttons-right-raw $RA raw 05 5A 03 00 07 00 02 --wait 3
step 02c-nv-F2D6 $RA raw 05 5A 06 00 00 0A D6 F2 64 00 --wait 1
step 02d-nv-F2E7 $RA raw 05 5A 06 00 00 0A E7 F2 64 00 --wait 1
step 02e-nv-F2EF $RA raw 05 5A 06 00 00 0A EF F2 64 00 --wait 1

if ask "Step 3: try the noise modes (Stay-Aware, then off, then noise cancelling). OK?"; then
    step 03a-aware $RA noise aware; note 03a "Did it switch to Stay-Aware (hear surroundings / voice prompt)?"
    step 03b-off   $RA noise off;   note 03b "Did it switch off?"
    step 03c-anc   $RA noise anc;   note 03c "Back to noise cancelling?"
fi

if ask "Step 4: check the EQ survives the case. OK?"; then
    echo "Put BOTH earbuds in the case, close the lid, wait 15 seconds, take them out,"
    echo "and wait until they say 'connected' (reconnect in Bluetooth settings if needed)."
    read -r -p "Press Enter when they are connected again..."
    step 04-status-after-case $RA status
    note 04 "Does it still sound quieter (the -12 EQ)?"
fi

cp -r ~/.local/state/railanc/logs "$R/logs" 2>/dev/null
tar czf "$R.tar.gz" "$R"
echo; echo "All done. Report: $(pwd)/$R.tar.gz"
echo "Send it back with:  scp $R.tar.gz root@192.168.1.69:/root/tmp/"
