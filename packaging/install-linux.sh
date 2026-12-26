#!/bin/sh
# Adds Pulse to your applications menu. Run it from inside the Pulse folder:
#   ./install-linux.sh
set -e
here="$(cd "$(dirname "$0")" && pwd)"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$apps" "$icons"
cp "$here/icon.png" "$icons/t-play.png"
sed "s|^Exec=.*|Exec=\"$here/Pulse\"|" "$here/t-play.desktop" > "$apps/t-play.desktop"
echo "Pulse is now in your applications menu."
