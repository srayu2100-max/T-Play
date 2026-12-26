#!/bin/bash
# Pulse player box: turn a small Ubuntu computer (64-bit Intel/AMD, Ubuntu Desktop 22.04 or 24.04) into a
# music player that starts Pulse by itself after power-on and keeps itself up to date.
#
#   sudo bash setup-player-box.sh            (asks nothing; run it once, then restart the computer)
#
# What it does:
#   * makes a user "tplay" that logs in automatically (no keyboard or screen needed afterwards)
#   * downloads the newest Pulse AppImage into that user's home (Pulse then updates itself there)
#   * starts Pulse at login, playing at once and in the background (tray)
#   * stops the computer from sleeping, locking the screen or suspending
# Afterwards: in the computer's BIOS, set "Restore on AC power loss" to "Power On", so it starts again
# after a power cut. Then set up Pulse itself (zones, Talio, schedule) once with a screen, or from Talio.
set -euo pipefail

USER_NAME="${TPLAY_USER:-tplay}"
REPO="srayu2100-max/T-Play"
ASSET="Pulse-Linux-x86_64.AppImage"
OLD_ASSET="T-Play-Linux-x86_64.AppImage"       # the file name of releases made before the rename: accepted, after ASSET
API="${TPLAY_RELEASE_API:-https://api.github.com/repos/$REPO/releases/latest}"   # (the tests point this elsewhere)

# fetch_appimage DEST: download the newest AppImage to DEST, but only when GitHub publishes its SHA-256 fingerprint
# and the file matches it. Nothing is left at DEST otherwise, and the return code is not zero.
fetch_appimage() {
  local dest="$1" tmp info url digest got
  tmp="$(mktemp)"
  info="$(curl -fsSL "$API" | python3 -c '
import json, sys
asset = ""
items = json.load(sys.stdin).get("assets", [])
for wanted in sys.argv[1:]:                    # the first name that has a file wins (the Pulse name before the T-Play name)
    for item in items:
        if item.get("name") == wanted and not asset:
            asset = "%s %s" % (item.get("browser_download_url", ""), item.get("digest") or "")
print(asset)' "$ASSET" "$OLD_ASSET")" || { echo "Could not read the Pulse release list."; rm -f "$tmp"; return 1; }
  url="${info%% *}"
  digest="${info#* }"
  if [ -z "$url" ]; then echo "No Pulse release with $ASSET found on GitHub yet. Publish a release first."; rm -f "$tmp"; return 1; fi
  case "$digest" in
    sha256:????????????????????????????????????????????????????????????????) ;;
    *) echo "The release has no SHA-256 fingerprint for $ASSET, so it was not installed."; rm -f "$tmp"; return 1 ;;
  esac
  curl -fL --retry 3 -o "$tmp" "$url" || { echo "The download failed."; rm -f "$tmp"; return 1; }
  got="sha256:$(sha256sum "$tmp" | cut -d' ' -f1)"
  if [ "$got" != "$digest" ]; then
    echo "The downloaded file does not match its published fingerprint, so it was not installed."
    rm -f "$tmp"; return 1
  fi
  mv "$tmp" "$dest"
  chmod 755 "$dest"
}

# The tests load only the function above.
if [ "${TPLAY_BOX_SOURCE_ONLY:-}" = "1" ]; then return 0 2>/dev/null || exit 0; fi

if [ "$(id -u)" -ne 0 ]; then echo "Run it with sudo: sudo bash $0"; exit 1; fi
if [ "$(uname -m)" != "x86_64" ]; then echo "Pulse player boxes need a 64-bit Intel or AMD computer."; exit 1; fi
. /etc/os-release
echo "Setting up a Pulse player box on $PRETTY_NAME"

# 1. Programs the AppImage and sound need.
apt-get update -qq
fuse_pkg=libfuse2
apt-cache show libfuse2t64 >/dev/null 2>&1 && fuse_pkg=libfuse2t64
apt-get install -y -qq curl python3 "$fuse_pkg" libxcb-cursor0 libva2 libva-drm2 >/dev/null

# 2. The user that runs Pulse. It has no password (it logs in by itself, and nobody types one for it): nothing to
#    write down or to leak. To sign in by hand later: sudo passwd tplay. To reach it over SSH, give a public key:
#    sudo TPLAY_SSH_KEY="ssh-ed25519 AAAA... you@laptop" bash setup-player-box.sh
if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash --groups audio "$USER_NAME"
  passwd -l "$USER_NAME" >/dev/null
  echo "Made the user '$USER_NAME' (no password; it logs in by itself)."
fi
home="$(getent passwd "$USER_NAME" | cut -d: -f6)"
if [ -n "${TPLAY_SSH_KEY:-}" ]; then
  install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$home/.ssh"
  printf '%s\n' "$TPLAY_SSH_KEY" >> "$home/.ssh/authorized_keys"
  chown "$USER_NAME:$USER_NAME" "$home/.ssh/authorized_keys"; chmod 600 "$home/.ssh/authorized_keys"
  echo "Added your SSH key for '$USER_NAME'."
fi

# 3. The newest Pulse, checked against the fingerprint GitHub publishes for it.
# A box set up before the rename already has T-Play.AppImage and a login entry that starts it: that file keeps its
# name (Pulse replaces it in place when it updates); a new box gets Pulse.AppImage.
image="$home/Pulse.AppImage"
[ -e "$home/T-Play.AppImage" ] && image="$home/T-Play.AppImage"
fetch_appimage "$image" || exit 1
chown "$USER_NAME:$USER_NAME" "$image"      # its own file, so Pulse can update itself

# 4. Start Pulse at login, and keep the screen and computer awake.
mkdir -p "$home/.config/autostart"
cat > "$home/.config/autostart/t-play.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Pulse
Exec=$image --autoplay --background
X-GNOME-Autostart-Delay=5
DESKTOP
cat > "$home/.config/autostart/t-play-awake.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Keep awake for Pulse
Exec=sh -c "gsettings set org.gnome.desktop.session idle-delay 0; gsettings set org.gnome.desktop.screensaver lock-enabled false; gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type nothing"
DESKTOP
chown -R "$USER_NAME:$USER_NAME" "$home/.config"
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true

# 5. Log in automatically.
for conf in /etc/gdm3/custom.conf /etc/gdm/custom.conf; do
  if [ -f "$conf" ]; then
    sed -i '/^AutomaticLogin/d' "$conf"
    sed -i "s/^\[daemon\]/[daemon]\nAutomaticLoginEnable=True\nAutomaticLogin=$USER_NAME/" "$conf"
    echo "Automatic login set in $conf"
  fi
done
if [ -d /etc/lightdm ]; then
  mkdir -p /etc/lightdm/lightdm.conf.d
  printf '[Seat:*]\nautologin-user=%s\nautologin-user-timeout=0\n' "$USER_NAME" > /etc/lightdm/lightdm.conf.d/50-t-play.conf
fi

echo
echo "Done. Restart the computer: it logs in as '$USER_NAME' and Pulse starts playing by itself."
echo "Remember the BIOS setting \"Restore on AC power loss: Power On\"."
