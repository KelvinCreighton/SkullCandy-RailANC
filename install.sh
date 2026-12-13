#!/bin/sh
# Installs the 'railanc' command for your user (no sudo, nothing downloaded).
# It links ~/.local/bin/railanc to this folder, so keep the folder where it is.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || { echo "Python 3.11 or newer is needed"; exit 1; }
python3 -c 'import socket; socket.AF_BLUETOOTH' 2>/dev/null || { echo "This Python has no Bluetooth socket support"; exit 1; }
command -v bluetoothctl >/dev/null || echo "note: bluetoothctl not found (sudo dnf install bluez)"
mkdir -p "$HOME/.local/bin"
ln -sf "$here/railanc.py" "$HOME/.local/bin/railanc"
echo "Installed: $HOME/.local/bin/railanc -> $here/railanc.py"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add ~/.local/bin to your PATH (Fedora does this by default after you log in again).";; esac
echo "Next: railanc setup"
