"""Automatic updates from T-Play's GitHub Releases.

check()    asks GitHub for the newest published release and returns an Update when it is
           newer than this copy and has a download for this system.
download() fetches that file and checks it against the SHA-256 fingerprint GitHub publishes.
install()  starts a small helper that waits for T-Play to quit, puts the new version in
           place, and starts it again with --autoplay so the music resumes.

Testing hooks (environment): TPLAY_UPDATE_API points at another release feed,
TPLAY_PRETEND_VERSION makes this copy report an older version.
"""

import hashlib
import json
import os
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


@dataclass
class Update:
    version: str        # "0.3.3"
    url: str            # download link of the file for this system
    name: str           # file name, e.g. T-Play-macOS.dmg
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


LINUX_ASSETS = {"appimage": "T-Play-Linux-x86_64.AppImage", "deb": "T-Play-Linux-amd64.deb",
                "folder": "T-Play-Linux.tar.gz"}
DEB_FOLDER = "/opt/t-play"
DEB_RECORD = "/var/lib/dpkg/info/t-play.list"


def asset_name(platform=None, kind=None):
    """The release file this copy updates from (on Linux it depends on how T-Play was installed)."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return "T-Play-Windows-Setup.exe"
    if platform == "darwin":
        return "T-Play-macOS.dmg"
    return LINUX_ASSETS.get(kind, LINUX_ASSETS["folder"])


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
    """/Applications/T-Play.app for /Applications/T-Play.app/Contents/MacOS/T-Play, else None."""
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
    wanted = asset_name(platform, kind)
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == wanted and asset.get("browser_download_url"):
            return Update(".".join(str(n) for n in parse_version(tag)), asset["browser_download_url"], wanted,
                          int(asset.get("size") or 0), str(asset.get("digest") or ""),
                          str(release.get("html_url") or RELEASES_PAGE))
    return None


def download(update, folder, progress=None, timeout=30, attempts=10, status=None, wait=None):
    """Download the update into folder and return the file's path. Checks size and SHA-256.

    Made for an unstable internet (owner, 8 Dec 2026: "after I click it shows cannot download"): when the
    connection drops or stalls, it waits a little and carries on from where it stopped (the part already
    downloaded is kept, also for the next try), up to attempts times.
    progress(percent, bytes done, bytes in all) is called as it goes (percent is -1 when the size is unknown);
    status(text) says when it is trying again."""
    import time
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, update.name)
    part = path + ".part"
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
    if update.digest.startswith("sha256:") and sha.hexdigest() != update.digest.split(":", 1)[1].lower():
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
                if progress:
                    progress(min(100, done * 100 // update.size) if update.size else -1, done, update.size or 0)
    if update.size and done < update.size:
        if done == sent:                          # all the server has, and it is too short: not a drop
            raise ValueError("The update download was incomplete.")
        raise OSError("the connection closed early")


# ---- installing ---------------------------------------------------------------

MAC_HELPER = r'''#!/bin/sh
# Replace the T-Play app with the one in the downloaded disk image, then start it again.
pid="$1"; dmg="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
mnt=$(mktemp -d /tmp/t-play-update.XXXXXX)
hdiutil attach "$dmg" -nobrowse -readonly -mountpoint "$mnt" || { echo "could not open the disk image"; exit 1; }
rm -rf "$target.new"
if ! ditto "$mnt/T-Play.app" "$target.new"; then hdiutil detach "$mnt" -quiet; echo "copy failed"; exit 1; fi
hdiutil detach "$mnt" -quiet
rm -rf "$target.old"
if mv "$target" "$target.old" && mv "$target.new" "$target"; then
  rm -rf "$target.old"
  xattr -dr com.apple.quarantine "$target" 2>/dev/null
  echo "installed"
else
  [ -d "$target.old" ] && [ ! -d "$target" ] && mv "$target.old" "$target"
  echo "could not replace the app"; exit 1
fi
[ "$relaunch" = "1" ] && open "$target" --args --autoplay
exit 0
'''

LINUX_HELPER = r'''#!/bin/sh
# Replace the T-Play folder with the one in the downloaded archive, then start it again.
pid="$1"; archive="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
rm -rf "$target.new"; mkdir -p "$target.new"
tar -xzf "$archive" -C "$target.new" || { echo "could not open the archive"; exit 1; }
[ -x "$target.new/T-Play/T-Play" ] || { echo "the archive has no T-Play app"; exit 1; }
rm -rf "$target.old"
if mv "$target" "$target.old" && mv "$target.new/T-Play" "$target"; then
  rm -rf "$target.old" "$target.new"
  echo "installed"
else
  [ -d "$target.old" ] && [ ! -d "$target" ] && mv "$target.old" "$target"
  echo "could not replace the folder"; exit 1
fi
[ "$relaunch" = "1" ] && nohup "$target/T-Play" --autoplay >/dev/null 2>&1 &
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
# Install the downloaded package (asks for the computer's password), then start T-Play again.
pid="$1"; package="$2"; target="$3"; relaunch="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 0.5; done
chmod 644 "$package"
if pkexec apt-get install -y "$package"; then
  echo "installed"
else
  echo "could not install the package"
fi
[ "$relaunch" = "1" ] && nohup "$target/T-Play" --autoplay >/dev/null 2>&1 &
exit 0
'''


def install(path, kind=None, executable=None, relaunch=True, log_folder=None, pid=None):
    """Start installing the downloaded file. The caller must then quit T-Play promptly.
    Returns the log file the helper writes to."""
    kind = kind or install_kind()
    executable = os.path.abspath(executable or sys.executable)
    log_folder = log_folder or os.path.dirname(path)
    log = os.path.join(log_folder, "update.log")
    if kind == "setup":
        command = [path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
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
        raise ValueError("This copy of T-Play cannot update itself. Download the new version from %s"
                         % RELEASES_PAGE)
    helper = os.path.join(tempfile.mkdtemp(prefix="t-play-update-"), "update.sh")
    with open(helper, "w") as f:
        f.write(script)
    command = "/bin/sh %s >%s 2>&1" % (" ".join(shlex.quote(a) for a in (
        helper, str(pid or os.getpid()), path, target, "1" if relaunch else "0")), shlex.quote(log))
    subprocess.Popen(["/bin/sh", "-c", command], start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return log
