#!/bin/bash
# Sets up railanc to apply your settings every time the Rail ANC earbuds connect.
#   ./tools/install-autostart.sh              install (or update) and start
#   ./tools/install-autostart.sh --uninstall  stop and remove the service (keeps your settings)
# No sudo needed: it runs as your user, starting when you log in.
set -e
cd "$(dirname "$0")/.."
UNIT="$HOME/.config/systemd/user/railanc-watch.service"

if [ "$1" = "--uninstall" ]; then
    systemctl --user disable --now railanc-watch.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "Removed the auto-apply service. Your settings in ~/.config/railanc are kept."
    exit 0
fi

./install.sh >/dev/null
RAILANC="$HOME/.local/bin/railanc"

# your preferred settings
mkdir -p "$HOME/.config/railanc"
PROFILE="$HOME/.config/railanc/profile.toml"
if [ -f "$PROFILE" ] && ! cmp -s ../spec/profiles/my-settings.toml "$PROFILE"; then
    cp "$PROFILE" "$PROFILE.bak"
    echo "Kept a copy of your previous profile in $PROFILE.bak"
fi
cp ../spec/profiles/my-settings.toml "$PROFILE"
echo "Settings to apply ($PROFILE):"
grep -v '^#' "$PROFILE" | sed '/^$/d; s/^/    /'

# which earbuds (needs them connected the first time)
if [ ! -f "$HOME/.config/railanc/config.toml" ]; then
    echo; echo "Finding your earbuds (they need to be connected now)..."
    "$RAILANC" setup
fi

# the service
mkdir -p "$(dirname "$UNIT")"
cp contrib/railanc-watch.service "$UNIT"
systemctl --user daemon-reload
systemctl --user enable railanc-watch.service >/dev/null 2>&1
systemctl --user restart railanc-watch.service
sleep 2
echo
if systemctl --user is-active --quiet railanc-watch.service; then
    echo "Done. Your settings are applied every time the earbuds connect (starting at each login)."
else
    echo "The service did not start. Its log:"; journalctl --user -u railanc-watch -n 20 --no-pager
    exit 1
fi
echo
echo "Useful commands:"
echo "  journalctl --user -u railanc-watch -f        watch what it does (Ctrl+C to stop watching)"
echo "  systemctl --user status railanc-watch        is it running?"
echo "  ./tools/install-autostart.sh --uninstall     turn it off"
echo "Keep this folder ($(pwd)) where it is: the service runs the program from here."
