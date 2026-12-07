#!/bin/bash
# T-Play player box: turn a small Ubuntu computer (64-bit Intel/AMD, Ubuntu Desktop 22.04 or 24.04) into a
# music player that starts T-Play by itself after power-on and keeps itself up to date.
#
#   sudo bash setup-player-box.sh            (asks nothing; run it once, then restart the computer)
#
# What it does:
#   * makes a user "tplay" that logs in automatically (no keyboard or screen needed afterwards)
#   * downloads the newest T-Play AppImage into that user's home (T-Play then updates itself there)
#   * starts T-Play at login, playing at once and in the background (tray)
#   * stops the computer from sleeping, locking the screen or suspending
# Afterwards: in the computer's BIOS, set "Restore on AC power loss" to "Power On", so it starts again
# after a power cut. Then set up T-Play itself (zones, Talio, schedule) once with a screen, or from Talio.
set -euo pipefail

USER_NAME="${TPLAY_USER:-tplay}"
REPO="srayu2100-max/T-Play"
ASSET="T-Play-Linux-x86_64.AppImage"

if [ "$(id -u)" -ne 0 ]; then echo "Run it with sudo: sudo bash $0"; exit 1; fi
if [ "$(uname -m)" != "x86_64" ]; then echo "T-Play player boxes need a 64-bit Intel or AMD computer."; exit 1; fi
. /etc/os-release
echo "Setting up a T-Play player box on $PRETTY_NAME"

# 1. Programs the AppImage and sound need.
apt-get update -qq
fuse_pkg=libfuse2
apt-cache show libfuse2t64 >/dev/null 2>&1 && fuse_pkg=libfuse2t64
apt-get install -y -qq curl "$fuse_pkg" libxcb-cursor0 libva2 libva-drm2 >/dev/null

# 2. The user that runs T-Play.
if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash --groups audio "$USER_NAME"
  password="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 12)"
  echo "$USER_NAME:$password" | chpasswd
  echo "Made the user '$USER_NAME' with the password: $password   (write it down)"
fi
home="$(getent passwd "$USER_NAME" | cut -d: -f6)"

# 3. The newest T-Play.
url="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" \
       | grep -o "\"browser_download_url\": *\"[^\"]*$ASSET\"" | head -n 1 | sed 's/.*"\(http[^"]*\)"/\1/')"
if [ -z "$url" ]; then echo "No T-Play release with $ASSET found on GitHub yet. Publish a release first."; exit 1; fi
curl -fL --retry 3 -o "$home/T-Play.AppImage" "$url"
chmod 755 "$home/T-Play.AppImage"
chown "$USER_NAME:$USER_NAME" "$home/T-Play.AppImage"      # its own file, so T-Play can update itself

# 4. Start T-Play at login, and keep the screen and computer awake.
mkdir -p "$home/.config/autostart"
cat > "$home/.config/autostart/t-play.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=T-Play
Exec=$home/T-Play.AppImage --autoplay --background
X-GNOME-Autostart-Delay=5
DESKTOP
cat > "$home/.config/autostart/t-play-awake.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Keep awake for T-Play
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
echo "Done. Restart the computer: it logs in as '$USER_NAME' and T-Play starts playing by itself."
echo "Remember the BIOS setting \"Restore on AC power loss: Power On\"."
