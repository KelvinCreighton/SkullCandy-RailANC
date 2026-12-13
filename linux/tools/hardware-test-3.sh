#!/bin/bash
# Third test on real Rail ANC earbuds: your touch controls, and Stay-Aware.  ./tools/hardware-test-3.sh
cd "$(dirname "$0")/.." || exit 1
R="test3-report-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$R"
RA="python3 ./railanc.py -v"
step() { local name=$1; shift; echo; echo "=== $name: $*"; { echo "\$ $*"; "$@"; echo "exit code: $?"; } 2>&1 | tee "$R/$name.txt"; }
ask() { read -r -p "$1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]; }
note() { read -r -p "$2 " n; echo "$n" > "$R/$1-notes.txt"; }

echo "Earbuds out of the case, in your ears, connected to this laptop (not to the phone)."
read -r -p "Press Enter when ready..."

if ask "Step 1: write your touch controls to both earbuds. OK?"; then
    step 01a-left  $RA buttons left  single=volume_down double=play_pause hold=track_back
    step 01b-right $RA buttons right single=volume_up   double=play_pause hold=track_forward
    echo
    echo "Play some music, then try each one:"
    echo "  LEFT:  single tap = volume down, double tap = play/pause, hold = previous track"
    echo "  RIGHT: single tap = volume up,   double tap = play/pause, hold = next track"
    note 01 "Which ones worked, and which didn't (and what did they do instead)?"
fi

if ask "Step 2: teach railanc Stay-Aware (you'll triple-tap once). OK?"; then
    echo; echo "Triple-tap an earbud (once or twice) until the voice prompt says Stay-Aware is on."
    step 02-learn-aware $RA learn-aware
    note 02 "Did you hear it switch to off and then back to Stay-Aware?"
    step 03a-anc   $RA noise anc;   note 03a "Noise cancelling on?"
    step 03b-aware $RA noise aware; note 03b "Stay-Aware on now?"
    step 03c-anc   $RA noise anc
fi

step 04-status $RA status

cp -r ~/.local/state/railanc/logs "$R/logs" 2>/dev/null
cp ~/.config/railanc/config.toml "$R/" 2>/dev/null
tar czf "$R.tar.gz" "$R"
echo; echo "All done. Report: $(pwd)/$R.tar.gz"
echo "Send it back with:  scp $R.tar.gz root@192.168.1.69:/root/tmp/"
