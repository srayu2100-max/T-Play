"""Automatic updates from Pulse's GitHub Releases.

check()    asks GitHub for the newest published release and returns an Update when it is
           newer than this copy and has a download for this system.
download() fetches that file and checks it against the SHA-256 fingerprint GitHub publishes.
install()  starts a small helper that waits for Pulse to quit, puts the new version in
           place, and starts it again with --autoplay so the music resumes.

Testing hooks (environment): TPLAY_UPDATE_API points at another release feed,
TPLAY_PRETEND_VERSION makes this copy report an older version.
"""

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from . import __version__
from .net import ssl_context
from .playlist import USER_AGENT

REPO = "srayu2100-max/T-Play"
RELEASES_PAGE = "https://github.com/%s/releases" % REPO
DEFAULT_API = "https://api.github.com/repos/%s/releases/latest" % REPO
TRUSTED_HOSTS = ("github.com", "api.github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com", "github-releases.githubusercontent.com")
CHECK_EVERY_HOURS = 6
MAX_UPDATE_BYTES = 1024 ** 3        # no update file is bigger than this
RELEASE_PATH = "/%s/releases/download/" % REPO   # where this project's release files live on GitHub


@dataclass
class Update:
    version: str        # "0.3.3"
    url: str            # download link of the file for this system
    name: str           # file name, e.g. Pulse-macOS.dmg (T-Play-macOS.dmg on releases made before the rename)
    size: int
    digest: str         # "sha256:<hex>" or ""
    page: str           # release page, for people to read


def api_url():
    return os.environ.get("TPLAY_UPDATE_API") or DEFAULT_API


def current_version():
    return os.environ.get("TPLAY_PRETEND_VERSION") or __version__


def parse_version(text):
    """"v0.3.2" -> (0, 3, 2). Stops at the first part that is not a number ("1.2.0-beta" -> (1, 2, 0))."""
    numbers = []
    for part in str(text).strip().lstrip("vV").split("."):
        digits = ""
        for char in part:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            break
        numbers.append(int(digits))
        if len(digits) != len(part):
            break
    return tuple(numbers)


LINUX_ASSETS = {"appimage": "Pulse-Linux-x86_64.AppImage", "deb": "Pulse-Linux-amd64.deb",
                "folder": "Pulse-Linux.tar.gz"}
# Releases before the rename to Pulse (and the copies the build still adds under the old names so that computers
# installed before the rename can update): checked after the Pulse names.
LEGACY_LINUX_ASSETS = {"appimage": "T-Play-Linux-x86_64.AppImage", "deb": "T-Play-Linux-amd64.deb",
                       "folder": "T-Play-Linux.tar.gz"}
LEGACY_WINDOWS_ASSET = "T-Play-Windows-Setup.exe"
LEGACY_MAC_ASSET = "T-Play-macOS.dmg"
# Unchanged on purpose: the Debian package and its folder keep the old names, so an update replaces the package.
DEB_FOLDER = "/opt/t-play"
DEB_RECORD = "/var/lib/dpkg/info/t-play.list"


def asset_name(platform=None, kind=None):
    """The release file this copy updates from (on Linux it depends on how Pulse was installed)."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return "Pulse-Windows-Setup.exe"
    if platform == "darwin":
        return "Pulse-macOS.dmg"
    return LINUX_ASSETS.get(kind, LINUX_ASSETS["folder"])


def asset_names(platform=None, kind=None):
    """Every release file name this copy accepts, the one to prefer first: the Pulse name, then the T-Play name
    that releases made before the rename (and the copies kept for older computers) carry."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        legacy = LEGACY_WINDOWS_ASSET
    elif platform == "darwin":
        legacy = LEGACY_MAC_ASSET
    else:
        legacy = LEGACY_LINUX_ASSETS.get(kind, LEGACY_LINUX_ASSETS["folder"])
    return [asset_name(platform, kind), legacy]


def installs_silently(kind):
    """False when installing needs someone to type the computer's password (the .deb package)."""
    return kind != "deb"


def install_kind(executable=None, platform=None, frozen=None):
    """How this copy was installed: "setup" (Windows installer), "app" (macOS .app), on Linux "appimage",
    "deb" (package in /opt/t-play) or "folder" (archive), or None when it cannot replace itself (run from
    code, or the Windows portable zip)."""
    executable = executable or sys.executable
    platform = platform or sys.platform
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not frozen:
        return None
    folder = os.path.dirname(os.path.abspath(executable))
    if platform.startswith("win"):
        return "setup" if os.path.exists(os.path.join(folder, "unins000.exe")) else None
    if platform == "darwin":
        return "app" if app_bundle(executable) else None
    appimage = os.environ.get("APPIMAGE", "")
    if appimage and os.path.isfile(appimage):
        return "appimage"
    if folder == DEB_FOLDER and os.path.exists(DEB_RECORD):
        return "deb"
    return "folder"


def app_bundle(executable):
    """/Applications/Pulse.app for /Applications/Pulse.app/Contents/MacOS/Pulse (or T-Play.app for a copy installed
    before the rename), else None."""
    path = os.path.abspath(executable)
    for _ in range(3):
        path = os.path.dirname(path)
    return path if path.endswith(".app") else None


def _trusted(url):
    parts = urlparse(url)
    if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost"):
        return True  # local test feeds only
    return parts.scheme == "https" and parts.hostname in TRUSTED_HOSTS


def _open(url, timeout):
    if not _trusted(url):
        raise ValueError("Refusing to update from an unexpected address: %s" % url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/vnd.github+json"})
    response = urllib.request.urlopen(request, timeout=timeout, context=ssl_context())
    if not _trusted(response.geturl()):
        response.close()
        raise ValueError("Update download was redirected to an unexpected address.")
    return response


def fetch_release(url=None, timeout=15):
    with _open(url or api_url(), timeout) as response:
        return json.loads(response.read(1024 * 1024).decode("utf-8"))


def check(release=None, platform=None, kind=None):
    """Return an Update if a newer release with a file for this system exists, else None."""
    if platform is None and kind is None:
        kind = install_kind()
    release = fetch_release() if release is None else release
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    tag = str(release.get("tag_name", ""))
    if not parse_version(tag) or parse_version(tag) <= parse_version(current_version()):
        return None
    assets = [a for a in release.get("assets") or [] if isinstance(a, dict) and a.get("browser_download_url")]
    for wanted in asset_names(platform, kind):             # the Pulse name first, then the old T-Play name
        for asset in assets:
            if asset.get("name") == wanted:
                return Update(".".join(str(n) for n in parse_version(tag)), asset["browser_download_url"], wanted,
                              int(asset.get("size") or 0), str(asset.get("digest") or ""),
                              str(release.get("html_url") or RELEASES_PAGE))
    return None


def verification(update):
    """How this update will be checked: "digest" (its SHA-256 fingerprint from GitHub) or "size" (no fingerprint, but
    it comes from this project's own release address over https and its size is announced). Raises ValueError
    for an update that can be checked in neither way."""
    digest = (update.digest or "").strip().lower()
    if re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        mode = "digest"
    else:
        parts = urlparse(update.url)
        if not (parts.scheme == "https" and parts.hostname == "github.com" and parts.path.startswith(RELEASE_PATH)
                and update.size > 0):
            raise ValueError("This update has no SHA-256 fingerprint and does not come from Pulse's release "
                             "address, so it was not installed. Download it from %s" % RELEASES_PAGE)
        mode = "size"
    if update.size > MAX_UPDATE_BYTES:
        raise ValueError("The update file is bigger than any Pulse update, so it was not installed.")
    return mode


def part_name(update):
    """The name of the partly downloaded file: one per version and fingerprint, so a file left from another
    download (or put there) is never taken for this one."""
    digest = (update.digest or "").lower()
    tag = digest.split(":", 1)[1][:16] if digest.startswith("sha256:") else "size"
    return "%s.%s.%s.part" % (update.name, re.sub(r"[^0-9A-Za-z.]", "_", str(update.version)), tag)


def download(update, folder, progress=None, timeout=30, attempts=10, status=None, wait=None):
    """Download the update into folder and return the file's path. Checks size and SHA-256.

    Made for an unstable internet (owner, 8 Dec 2026: "after I click it shows cannot download"): when the
    connection drops or stalls, it waits a little and carries on from where it stopped (the part already
    downloaded is kept, also for the next try), up to attempts times.
    progress(percent, bytes done, bytes in all) is called as it goes (percent is -1 when the size is unknown);
    status(text) says when it is trying again.

    The file is always checked against its SHA-256 fingerprint, also when a part of the right size was already
    there. An update with no fingerprint is only taken from this project's release address with its announced size
    (see verification()); then a part of an earlier try is never carried on from."""
    import time
    mode = verification(update)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, update.name)
    part = os.path.join(folder, part_name(update))
    for name in os.listdir(folder):                    # parts of other versions, and old-style names
        if name.endswith(".part") and name != os.path.basename(part):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
    if mode == "size" and os.path.exists(part):
        os.remove(part)                                # nothing proves what is in it
    wait = wait or time.sleep
    for attempt in range(1, attempts + 1):
        try:
            _download_once(update, part, progress, timeout)
            break
        except ValueError:
            if os.path.exists(part):
                os.remove(part)                    # wrong file: never carry on from it
            raise
        except Exception as error:                 # dropped, stalled, refused: try again from where it stopped
            if attempt == attempts:
                raise OSError("The internet connection kept dropping (%s). What was downloaded is kept: "
                              "try again to carry on." % (error,)) from error
            pause = min(30, 2 * attempt)
            if status:
                status("Connection lost (%s). Trying again in %d s (%d of %d)…" % (_short(error), pause, attempt,
                                                                                   attempts - 1))
            wait(pause)
    sha = hashlib.sha256()
    with open(part, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
    done = os.path.getsize(part)
    if update.size and done != update.size:
        os.remove(part)
        raise ValueError("The update download was incomplete.")
    if mode == "digest" and sha.hexdigest() != update.digest.strip().split(":", 1)[1].lower():
        os.remove(part)
        raise ValueError("The update file does not match its published fingerprint.")
    os.replace(part, path)
    return path


def _short(error):
    text = str(error) or type(error).__name__
    return text if len(text) < 80 else text[:77] + "..."


def _download_once(update, part, progress, timeout):
    """Fetch what is missing of part (all of it, or from where an earlier try stopped)."""
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if update.size and have >= update.size:
        return
    if not _trusted(update.url):
        raise ValueError("Refusing to update from an unexpected address: %s" % update.url)
    headers = {"User-Agent": USER_AGENT}
    if have:
        headers["Range"] = "bytes=%d-" % have
    request = urllib.request.Request(update.url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=timeout, context=ssl_context())
    except urllib.error.HTTPError as error:
        if error.code == 416:                     # nothing more to fetch: the file is shorter than announced
            raise ValueError("The update download was incomplete.") from error
        raise
    with response:
        if not _trusted(response.geturl()):
            raise ValueError("Update download was redirected to an unexpected address.")
        if have and response.status != 206:      # the server sends it all again: start the file again
            have = 0
        try:
            sent = int(response.headers.get("Content-Length") or -1) + have
        except ValueError:
            sent = -1
        done = have
        with open(part, "ab" if have else "wb") as out:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if update.size and done > update.size:
                    raise ValueError("The update download is bigger than announced.")
                if progress:
                    progress(min(100, done * 100 // update.size) if update.size else -1, done, update.size or 0)
    if update.size and done < update.size:
        if done == sent:                          # all the server has, and it is too short: not a drop
            raise ValueError("The update download was incomplete.")
        raise OSError("the connection closed early")


# ---- installing ---------------------------------------------------------------

MAC_HELPER = r'''#!/bin/sh
# Replace the Pulse app with the one in the downloaded disk image, then start it again.
pid="$1"; dmg="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
mnt=$(mktemp -d /tmp/t-play-update.XXXXXX)
hdiutil attach "$dmg" -nobrowse -readonly -mountpoint "$mnt" || { echo "could not open the disk image"; exit 1; }
rm -rf "$target.new"
# The disk image holds Pulse.app (a release made before the rename holds T-Play.app). The app keeps the folder
# name and place it already has on this computer.
src=""
for name in Pulse.app T-Play.app; do [ -d "$mnt/$name" ] && { src="$mnt/$name"; break; }; done
[ -n "$src" ] || { hdiutil detach "$mnt" -quiet; echo "the disk image has no app"; exit 1; }
if ! ditto "$src" "$target.new"; then hdiutil detach "$mnt" -quiet; echo "copy failed"; exit 1; fi
hdiutil detach "$mnt" -quiet
# Gatekeeper's quarantine mark is left alone. A copy that was signed must be replaced by a signed one that macOS
# accepts: the new app has to pass the same checks the running one passes.
if codesign --verify --deep --strict "$target" >/dev/null 2>&1; then
  if ! codesign --verify --deep --strict "$target.new" >/dev/null 2>&1; then
    rm -rf "$target.new"; echo "the new app's signature is not valid: not installed"; exit 1
  fi
  if spctl --assess --type execute "$target" >/dev/null 2>&1 && ! spctl --assess --type execute "$target.new" >/dev/null 2>&1; then
    rm -rf "$target.new"; echo "macOS does not accept the new app: not installed"; exit 1
  fi
fi
rm -rf "$target.old"
if mv "$target" "$target.old" && mv "$target.new" "$target"; then
  rm -rf "$target.old"
  echo "installed"
else
  [ -d "$target.old" ] && [ ! -d "$target" ] && mv "$target.old" "$target"
  echo "could not replace the app"; exit 1
fi
[ "$relaunch" = "1" ] && open "$target" --args --autoplay
exit 0
'''

LINUX_HELPER = r'''#!/bin/sh
# Replace the Pulse folder with the one in the downloaded archive, then start it again.
pid="$1"; archive="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
rm -rf "$target.new"; mkdir -p "$target.new"
tar -xzf "$archive" -C "$target.new" || { echo "could not open the archive"; exit 1; }
# The archive holds the folder Pulse (with the program Pulse). The folder T-Play with the program T-Play is the
# older layout; both are accepted.
top=""
for name in Pulse T-Play; do [ -x "$target.new/$name/$name" ] || [ -x "$target.new/$name/Pulse" ] && { top="$name"; break; }; done
[ -n "$top" ] || { echo "the archive has no Pulse app"; exit 1; }
rm -rf "$target.old"
if mv "$target" "$target.old" && mv "$target.new/$top" "$target"; then
  rm -rf "$target.old" "$target.new"
  echo "installed"
else
  [ -d "$target.old" ] && [ ! -d "$target" ] && mv "$target.old" "$target"
  echo "could not replace the folder"; exit 1
fi
# Menu entries and login entries made before the rename start ".../T-Play": keep that name working.
if [ -x "$target/Pulse" ] && [ ! -e "$target/T-Play" ]; then ln -s Pulse "$target/T-Play"; fi
program="$target/Pulse"; [ -x "$program" ] || program="$target/T-Play"
[ "$relaunch" = "1" ] && nohup "$program" --autoplay >/dev/null 2>&1 &
exit 0
'''


APPIMAGE_HELPER = r'''#!/bin/sh
# Put the downloaded AppImage in place of the running one, then start it again.
pid="$1"; image="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
cp "$image" "$target.new" && chmod 755 "$target.new" || { echo "could not copy the new AppImage"; exit 1; }
mv -f "$target.new" "$target" || { rm -f "$target.new"; echo "could not replace the AppImage"; exit 1; }
echo "installed"
[ "$relaunch" = "1" ] && nohup "$target" --autoplay >/dev/null 2>&1 &
exit 0
'''

DEB_HELPER = r'''#!/bin/sh
# Install the downloaded package (asks for the computer's password), then start Pulse again.
pid="$1"; package="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
chmod 644 "$package"
if pkexec apt-get install -y "$package"; then
  echo "installed"
else
  echo "could not install the package"
fi
# The package keeps its folder /opt/t-play. Its program is Pulse (T-Play before the rename: a link of that name
# is in the new package, so menu and login entries made earlier still start it).
program="$target/Pulse"; [ -x "$program" ] || program="$target/T-Play"
[ "$relaunch" = "1" ] && nohup "$program" --autoplay >/dev/null 2>&1 &
exit 0
'''


def windows_signer(path, run=subprocess.run):
    """(status, signer) of a Windows file's Authenticode signature, e.g. ("Valid", "CN=...")."""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $args[0]; $s.Status; "
              "if ($s.SignerCertificate) { $s.SignerCertificate.Subject }")
    done = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script, path], capture_output=True,
               text=True, timeout=60)
    lines = (done.stdout or "").strip().splitlines()
    return (lines[0].strip() if lines else ""), (lines[1].strip() if len(lines) > 1 else "")


def publisher(subject):
    """The publisher name in a certificate subject: its CN, else its O. A renewed certificate keeps this name
    while other parts (L, C, serial number, OV or EV) may change."""
    import re
    for field in ("CN", "O"):
        match = re.search(r'(?:^|,\s*)%s=("(?:[^"]|"")*"|[^,]*)' % field, subject or "")
        if match and match.group(1).strip('" '):
            return match.group(1).strip('" ').lower()
    return ""


def check_windows_signature(installer, current_exe, run=subprocess.run):
    """Policy: when the Pulse running now is signed, the installer must be validly signed by the same publisher name
    (CN, or O), else it is refused. When this copy is not signed there is nothing to compare with: the installer is
    allowed (it still needs its SHA-256 fingerprint). Raises ValueError, saying how to install by hand."""
    try:
        status, signer = windows_signer(current_exe, run)
    except (OSError, subprocess.SubprocessError):
        return                                   # no way to look at this copy's own signature
    if status != "Valid":
        return
    new_status, new_signer = windows_signer(installer, run)
    if new_status != "Valid" or not publisher(signer) or publisher(new_signer) != publisher(signer):
        raise ValueError("The update's signature is not from the same publisher as this Pulse (%s): not installed. "
                         "Download the setup from %s and run it by hand." % (new_status or "no signature",
                                                                           RELEASES_PAGE))


APP_ID = "{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}"     # AppId in packaging/windows/Pulse.iss


class NeedsAdministrator(ValueError):
    """This copy was installed for every user and only an administrator can update it."""


def _registry_location(hive, wow=0):
    """InstallLocation of Pulse's uninstall entry in a registry hive ("HKCU" or "HKLM"), or None."""
    import winreg
    root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    try:
        with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\%s_is1" % APP_ID, 0,
                            winreg.KEY_READ | wow) as key:
            return winreg.QueryValueEx(key, "InstallLocation")[0]
    except OSError:
        return None


def _can_write(folder):
    try:
        probe = os.path.join(folder, ".tplay-write-test-%d" % os.getpid())
        with open(probe, "w"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def windows_install_scope(executable, registry=None, can_write=None, is_admin=None):
    """"/CURRENTUSER" or "/ALLUSERS": how the running copy was installed, so the silent installer updates it and
    does not make a second copy. Read from the installer's own uninstall entry (HKCU: this user only, HKLM: every
    user) whose InstallLocation is this copy's folder, not guessed from the folder: a per-user install may be
    anywhere. Without an entry (a copy that was moved), a folder this user can write to counts as per-user.
    Raises NeedsAdministrator when only an administrator can update this copy."""
    registry = registry or _registry_location
    folder = os.path.normcase(os.path.abspath(os.path.dirname(executable)))

    def same(location):
        return bool(location) and os.path.normcase(os.path.abspath(str(location))) == folder
    try:
        if same(registry("HKCU")):
            return "/CURRENTUSER"
        if same(registry("HKLM")):
            all_users = True
        else:
            all_users = None
    except (ImportError, OSError):               # not Windows: no registry
        all_users = None
    if all_users is None:
        if (can_write or _can_write)(os.path.dirname(executable)):
            return "/CURRENTUSER"
        all_users = True
    if is_admin is None:
        try:
            import ctypes
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            is_admin = False
    if not is_admin:
        raise NeedsAdministrator("This copy of Pulse is installed for every user of this computer: an administrator "
                                 "must update it (or run the new setup as administrator).")
    return "/ALLUSERS"


def install(path, kind=None, executable=None, relaunch=True, log_folder=None, pid=None):
    """Start installing the downloaded file. The caller must then quit Pulse promptly.
    Returns the log file the helper writes to."""
    kind = kind or install_kind()
    executable = os.path.abspath(executable or sys.executable)
    log_folder = log_folder or os.path.dirname(path)
    log = os.path.join(log_folder, "update.log")
    if kind == "setup":
        check_windows_signature(path, executable)
        command = [path, windows_install_scope(executable), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                   "/RELAUNCH=%d" % int(relaunch), "/LOG=%s" % log]
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(command, creationflags=flags, close_fds=True)
        return log
    if kind == "app":
        script, target = MAC_HELPER, app_bundle(executable)
    elif kind == "folder":
        script, target = LINUX_HELPER, os.path.dirname(executable)
    elif kind == "appimage":
        script, target = APPIMAGE_HELPER, os.environ["APPIMAGE"]
    elif kind == "deb":
        script, target = DEB_HELPER, os.path.dirname(executable)
    else:
        raise ValueError("This copy of Pulse cannot update itself. Download the new version from %s"
                         % RELEASES_PAGE)
    helper = os.path.join(tempfile.mkdtemp(prefix="t-play-update-"), "update.sh")
    with open(helper, "w") as f:
        f.write(script)
    command = "/bin/sh %s >%s 2>&1" % (" ".join(shlex.quote(a) for a in (
        helper, str(pid or os.getpid()), path, target, "1" if relaunch else "0")), shlex.quote(log))
    subprocess.Popen(["/bin/sh", "-c", command], start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return log
