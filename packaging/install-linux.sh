#!/bin/sh
# Adds T-Play to your applications menu. Run it from inside the T-Play folder:
#   ./install-linux.sh
set -e
here="$(cd "$(dirname "$0")" && pwd)"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$apps" "$icons"
cp "$here/icon.png" "$icons/t-play.png"
sed "s|^Exec=.*|Exec=\"$here/T-Play\"|" "$here/t-play.desktop" > "$apps/t-play.desktop"
echo "T-Play is now in your applications menu."
