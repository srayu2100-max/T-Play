import functools
import hashlib
import http.server
import os
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

from tplay import updater


def release(tag="v9.9.9", names=("Pulse-Windows-Setup.exe", "Pulse-macOS.dmg", "Pulse-Linux.tar.gz"), **extra):
    data = {"tag_name": tag, "draft": False, "prerelease": False, "html_url": "https://github.com/x/releases/tag/" + tag,
            "assets": [{"name": n, "browser_download_url": "https://github.com/x/releases/download/%s/%s" % (tag, n),
                        "size": 10, "digest": "sha256:" + "0" * 64} for n in names]}
    data.update(extra)
    return data


def test_versions():
    assert updater.parse_version("v0.3.2") == (0, 3, 2)
    assert updater.parse_version("1.2.0-beta") == (1, 2, 0)
    assert updater.parse_version("v0.10.0") > updater.parse_version("v0.9.9")
    assert updater.parse_version("nonsense") == ()


def test_check_picks_the_file_for_this_system(monkeypatch):
    monkeypatch.setenv("TPLAY_PRETEND_VERSION", "0.3.2")
    for platform, name in (("win32", "Pulse-Windows-Setup.exe"), ("darwin", "Pulse-macOS.dmg"),
                           ("linux", "Pulse-Linux.tar.gz")):
        update = updater.check(release(), platform)
        assert update.name == name and update.version == "9.9.9" and update.digest.startswith("sha256:")
    assert updater.check(release("v0.3.2"), "linux") is None             # same version
    assert updater.check(release("v0.3.1"), "linux") is None             # older
    assert updater.check(release(draft=True), "linux") is None
    assert updater.check(release(prerelease=True), "linux") is None
    assert updater.check(release(names=("other.zip",)), "linux") is None   # no file for this system


def test_only_github_or_local_test_addresses_are_used():
    assert updater._trusted("https://github.com/srayu2100-max/T-Play/releases/download/v1/x.dmg")
    assert updater._trusted("https://objects.githubusercontent.com/abc")
    assert updater._trusted("http://127.0.0.1:8000/x")
    assert not updater._trusted("http://github.com/x")                   # not https
    assert not updater._trusted("https://evil.test/x.dmg")


def test_install_kind(tmp_path):
    exe = tmp_path / "Pulse.exe"
    exe.write_text("x")
    assert updater.install_kind(str(exe), "win32", frozen=True) is None   # portable zip
    (tmp_path / "unins000.exe").write_text("x")
    assert updater.install_kind(str(exe), "win32", frozen=True) == "setup"
    assert updater.install_kind("/Applications/Pulse.app/Contents/MacOS/Pulse", "darwin", frozen=True) == "app"
    assert updater.app_bundle("/Applications/Pulse.app/Contents/MacOS/Pulse") == os.path.abspath(
        "/Applications/Pulse.app")
    assert updater.install_kind("/opt/Pulse/Pulse", "linux", frozen=True) == "folder"
    assert updater.install_kind("/usr/bin/python3", "linux", frozen=False) is None


@pytest.fixture
def server(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
    handler.log_message = lambda *a: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield web, "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def test_download_checks_size_and_fingerprint(tmp_path, server):
    web, base = server
    data = b"new Pulse" * 1000
    (web / "Pulse-Linux.tar.gz").write_bytes(data)
    good = updater.Update("9.9.9", base + "/Pulse-Linux.tar.gz", "Pulse-Linux.tar.gz", len(data),
                          "sha256:" + hashlib.sha256(data).hexdigest(), base)
    path = updater.download(good, str(tmp_path / "dl"))
    assert Path(path).read_bytes() == data
    bad = updater.Update("9.9.9", good.url, good.name, len(data), "sha256:" + "0" * 64, base)
    with pytest.raises(ValueError, match="fingerprint"):
        updater.download(bad, str(tmp_path / "dl2"))
    assert os.listdir(tmp_path / "dl2") == []
    short = updater.Update("9.9.9", good.url, good.name, len(data) + 5, "sha256:" + hashlib.sha256(data).hexdigest(), base)
    with pytest.raises(ValueError, match="incomplete"):
        updater.download(short, str(tmp_path / "dl3"))


def test_check_reads_a_release_feed(monkeypatch, server):
    import json
    web, base = server
    (web / "release.json").write_text(json.dumps(release()))
    monkeypatch.setenv("TPLAY_UPDATE_API", base + "/release.json")
    monkeypatch.setenv("TPLAY_PRETEND_VERSION", "0.0.1")
    assert updater.check(platform="linux").name == "Pulse-Linux.tar.gz"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the Linux / macOS helper is a shell script")
def test_linux_helper_replaces_the_folder(tmp_path):
    """The real helper script: waits for Pulse to quit, swaps in the new folder, keeps settings elsewhere."""
    installed = tmp_path / "apps" / "Pulse"
    installed.mkdir(parents=True)
    (installed / "Pulse").write_text("#!/bin/sh\necho old\n")
    os.chmod(installed / "Pulse", 0o755)
    (installed / "OLD_FILE").write_text("x")

    new = tmp_path / "build" / "Pulse"
    new.mkdir(parents=True)
    (new / "Pulse").write_text("#!/bin/sh\necho new\n")
    os.chmod(new / "Pulse", 0o755)
    archive = tmp_path / "Pulse-Linux.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(new, arcname="Pulse")

    running = subprocess.Popen(["sleep", "1"])                  # stands in for the Pulse that is quitting
    log = updater.install(str(archive), "folder", executable=str(installed / "Pulse"), relaunch=False,
                          log_folder=str(tmp_path), pid=running.pid)
    running.wait()
    for _ in range(100):
        if os.path.exists(log) and "installed" in Path(log).read_text():
            break
        time.sleep(0.1)
    assert "installed" in Path(log).read_text()
    assert subprocess.run([str(installed / "Pulse")], capture_output=True, text=True).stdout.strip() == "new"
    assert not (installed / "OLD_FILE").exists()
    assert sorted(os.listdir(tmp_path / "apps")) == ["Pulse"]   # no leftovers


def test_linux_package_kinds(tmp_path, monkeypatch):
    image = tmp_path / "Pulse.AppImage"
    image.write_bytes(b"old")
    monkeypatch.setenv("APPIMAGE", str(image))
    assert updater.install_kind("/tmp/.mount_x/Pulse", "linux", frozen=True) == "appimage"
    monkeypatch.delenv("APPIMAGE")
    assert updater.install_kind("/opt/t-play/Pulse", "linux", frozen=True) in ("deb", "folder")
    assert updater.asset_name("linux", "appimage") == "Pulse-Linux-x86_64.AppImage"
    assert updater.asset_name("linux", "deb") == "Pulse-Linux-amd64.deb"
    assert updater.asset_name("linux") == "Pulse-Linux.tar.gz"
    assert not updater.installs_silently("deb") and updater.installs_silently("appimage")
    release = {"tag_name": "v99.0", "assets": [
        {"name": n, "browser_download_url": "https://github.com/x/" + n, "size": 1}
        for n in ("Pulse-Linux.tar.gz", "Pulse-Linux-x86_64.AppImage", "Pulse-Linux-amd64.deb")]}
    assert updater.check(release, "linux", "appimage").name == "Pulse-Linux-x86_64.AppImage"
    assert updater.check(release, "linux", "deb").name == "Pulse-Linux-amd64.deb"


@pytest.mark.skipif(sys.platform == "win32", reason="shell helper")
def test_appimage_helper_replaces_the_file(tmp_path):
    import subprocess
    target, new = tmp_path / "Pulse.AppImage", tmp_path / "download.AppImage"
    target.write_bytes(b"old")
    new.write_bytes(b"new")
    helper = tmp_path / "update.sh"
    helper.write_text(updater.APPIMAGE_HELPER)
    out = subprocess.run(["/bin/sh", str(helper), "999999", str(new), str(target), "0"], capture_output=True,
                         text=True, timeout=30).stdout
    assert "installed" in out and target.read_bytes() == b"new" and os.access(str(target), os.X_OK)


def test_a_download_carries_on_after_the_connection_drops(tmp_path):
    """Owner, 8 Dec 2026, on a venue's unstable internet: "after I click it shows cannot download"."""
    data = os.urandom(3 * 256 * 1024 + 1000)
    requests = []

    class Flaky(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            start = 0
            if self.headers.get("Range"):
                start = int(self.headers["Range"].split("=")[1].rstrip("-"))
            requests.append(start)
            body = data[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if len(requests) <= 2:                       # the first two tries drop part-way
                self.wfile.write(body[:300 * 1024])
                self.wfile.flush()
                self.connection.close()
                return
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = "http://127.0.0.1:%d/Pulse-Windows-Setup.exe" % server.server_address[1]
        update = updater.Update("9.9.9", url, "Pulse-Windows-Setup.exe", len(data),
                                "sha256:" + hashlib.sha256(data).hexdigest(), url)
        said, seen = [], []
        path = updater.download(update, str(tmp_path / "dl"), progress=lambda p, d, t: seen.append(p),
                                status=said.append, wait=lambda _s: None)
        assert Path(path).read_bytes() == data
        assert requests[0] == 0 and requests[1] > 0 and requests[2] > requests[1]   # carried on each time
        assert len(said) == 2 and "Trying again" in said[0] and seen[-1] == 100
    finally:
        server.shutdown()
        server.server_close()


def test_a_download_that_keeps_failing_says_so_and_keeps_what_it_has(tmp_path):
    def refuse(*_a, **_k):
        raise OSError("timed out")
    import urllib.request
    url = "https://github.com/x/releases/download/v9/Pulse-Windows-Setup.exe"
    update = updater.Update("9.9.9", url, "Pulse-Windows-Setup.exe", 10, "sha256:" + "a" * 64, url)
    original = urllib.request.urlopen
    urllib.request.urlopen = refuse
    try:
        with pytest.raises(OSError, match="kept dropping"):
            updater.download(update, str(tmp_path / "dl"), attempts=3, wait=lambda _s: None)
    finally:
        urllib.request.urlopen = original


# ---- what makes an update acceptable (security audit, finding 10) ----------------------------------------------

REAL = "https://github.com/srayu2100-max/T-Play/releases/download/v9.9.9/Pulse-Linux.tar.gz"


def test_an_update_with_no_fingerprint_is_refused_unless_it_is_from_the_release_address(tmp_path, server):
    web, base = server
    data = b"new Pulse" * 1000
    (web / "Pulse-Linux.tar.gz").write_bytes(data)
    # No digest and not from the project's release address (a local address, another repository, plain http).
    for url in (base + "/Pulse-Linux.tar.gz", "https://github.com/someone/else/releases/download/v9/x.tar.gz",
                REAL.replace("https://", "http://"), "https://api.github.com/x"):
        update = updater.Update("9.9.9", url, "Pulse-Linux.tar.gz", len(data), "", url)
        with pytest.raises(ValueError, match="fingerprint"):
            updater.download(update, str(tmp_path / "dl"))
    assert not os.path.exists(tmp_path / "dl") or os.listdir(tmp_path / "dl") == []
    # A malformed digest counts as none.
    update = updater.Update("9.9.9", base + "/Pulse-Linux.tar.gz", "Pulse-Linux.tar.gz", len(data), "sha256:abc", base)
    with pytest.raises(ValueError):
        updater.download(update, str(tmp_path / "dl"))
    # No size announced: nothing to check against.
    with pytest.raises(ValueError):
        updater.verification(updater.Update("9.9.9", REAL, "Pulse-Linux.tar.gz", 0, "", REAL))
    assert updater.verification(updater.Update("9.9.9", REAL, "Pulse-Linux.tar.gz", 10, "", REAL)) == "size"
    with pytest.raises(ValueError, match="bigger"):
        updater.verification(updater.Update("9.9.9", REAL, "Pulse-Linux.tar.gz", 2 * 1024 ** 3, "", REAL))


def test_size_only_updates_from_the_release_address_are_checked_for_size_and_never_resumed(tmp_path, monkeypatch):
    data = b"X" * 5000
    folder = tmp_path / "dl"
    folder.mkdir()
    update = updater.Update("9.9.9", REAL, "Pulse-Linux.tar.gz", len(data), "", REAL)
    planted = folder / updater.part_name(update)
    planted.write_bytes(b"PLANTED" * 100)
    seen = []

    def fake_download(upd, part, progress, timeout):
        seen.append(os.path.exists(part))
        Path(part).write_bytes(data)
    monkeypatch.setattr(updater, "_download_once", fake_download)
    path = updater.download(update, str(folder))
    assert seen == [False] and Path(path).read_bytes() == data       # the planted part was thrown away first
    short = updater.Update("9.9.9", REAL, "Pulse-Linux.tar.gz", len(data) + 1, "", REAL)
    with pytest.raises(ValueError, match="incomplete"):
        updater.download(short, str(folder))


def test_a_stale_part_of_the_announced_size_is_not_installed(tmp_path, server):
    web, base = server
    data = b"genuine update" * 1000
    (web / "Pulse-Linux.tar.gz").write_bytes(data)
    update = updater.Update("9.9.9", base + "/Pulse-Linux.tar.gz", "Pulse-Linux.tar.gz", len(data),
                            "sha256:" + hashlib.sha256(data).hexdigest(), base)
    folder = tmp_path / "dl"
    folder.mkdir()
    old_style = folder / "Pulse-Linux.tar.gz.part"
    old_style.write_bytes(b"x" * len(data))                          # the name every version used to share
    other = folder / "Pulse-Linux.tar.gz.0.5.0.1234.part"
    other.write_bytes(b"y" * 10)
    named = folder / updater.part_name(update)
    named.write_bytes(b"z" * len(data))                              # right size, wrong content, right name
    with pytest.raises(ValueError, match="fingerprint"):
        updater.download(update, str(folder))
    assert not old_style.exists() and not other.exists() and not named.exists()
    path = updater.download(update, str(folder))                     # and a clean try works
    assert Path(path).read_bytes() == data
    assert updater.part_name(update) != updater.part_name(
        updater.Update("9.9.10", update.url, update.name, update.size, update.digest, base))


def test_an_update_bigger_than_announced_is_stopped(tmp_path, server):
    web, base = server
    data = b"A" * 100000
    (web / "Pulse-Linux.tar.gz").write_bytes(data)
    update = updater.Update("9.9.9", base + "/Pulse-Linux.tar.gz", "Pulse-Linux.tar.gz", 1000,
                            "sha256:" + hashlib.sha256(data).hexdigest(), base)
    with pytest.raises(ValueError, match="bigger"):
        updater.download(update, str(tmp_path / "dl"))
    assert os.listdir(tmp_path / "dl") == []


def run_mac_helper(tmp_path, signed_old, new_ok, image_app="Pulse.app"):
    """Run the macOS update helper on this computer with pretend hdiutil, ditto, codesign and spctl."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    # "hdiutil attach ... -mountpoint DIR": the disk image holds one app, named as the release made it.
    (bin_dir / "hdiutil").write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = "-mountpoint" ] && mkdir -p "$2/$IMAGE_APP"; shift; done\nexit 0\n')
    (bin_dir / "ditto").write_text('#!/bin/sh\nmkdir -p "$2"; echo new > "$2/marker"\n')
    (bin_dir / "codesign").write_text('#!/bin/sh\ncase "$4" in *.new) [ "$NEW_OK" = 1 ] || exit 1;; *) [ "$OLD_SIGNED" = 1 ] || exit 1;; esac\nexit 0\n')
    (bin_dir / "spctl").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "open").write_text("#!/bin/sh\nexit 0\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    target = tmp_path / "Pulse.app"
    target.mkdir()
    (target / "marker").write_text("old")
    helper = tmp_path / "update.sh"
    helper.write_text(updater.MAC_HELPER)
    env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]), OLD_SIGNED="1" if signed_old else "0",
               NEW_OK="1" if new_ok else "0",
               IMAGE_APP=image_app)
    out = subprocess.run(["/bin/sh", str(helper), "999999", str(tmp_path / "x.dmg"), str(target), "0"], env=env,
                         capture_output=True, text=True, timeout=60).stdout
    return out, (target / "marker").read_text().strip()


@pytest.mark.skipif(sys.platform == "win32", reason="runs the macOS helper with /bin/sh")
def test_the_mac_helper_keeps_gatekeepers_checks(tmp_path):
    assert "xattr" not in updater.MAC_HELPER and "codesign --verify --deep --strict" in updater.MAC_HELPER
    out, marker = run_mac_helper(tmp_path / "a", signed_old=True, new_ok=False)
    assert "not installed" in out and marker == "old"                # a bad signature never replaces a good app
    out, marker = run_mac_helper(tmp_path / "b", signed_old=True, new_ok=True)
    assert "installed" in out and marker == "new"
    out, marker = run_mac_helper(tmp_path / "c", signed_old=False, new_ok=False)   # an unsigned copy can still update
    assert "installed" in out and marker == "new"


def test_the_install_scope_comes_from_the_uninstall_entry_not_from_the_folder():
    exe = "/home/u/Apps/Pulse/Pulse.exe"
    here = os.path.dirname(exe)
    entries = lambda hkcu=None, hklm=None: (lambda hive: {"HKCU": hkcu, "HKLM": hklm}[hive])      # noqa: E731
    # A per-user install in a folder of the user's choosing (not AppData\Local): still per-user, no admin needed.
    assert updater.windows_install_scope(exe, entries(hkcu=here), can_write=lambda f: False, is_admin=False) == "/CURRENTUSER"
    # An all-users install: an administrator is needed, otherwise /ALLUSERS.
    with pytest.raises(updater.NeedsAdministrator, match="administrator"):
        updater.windows_install_scope(exe, entries(hklm=here), can_write=lambda f: True, is_admin=False)
    assert updater.windows_install_scope(exe, entries(hklm=here), is_admin=True) == "/ALLUSERS"
    # No entry (a copy that was moved): a folder the user can write to is theirs; one they cannot needs an administrator.
    assert updater.windows_install_scope(exe, entries(), can_write=lambda f: True, is_admin=False) == "/CURRENTUSER"
    with pytest.raises(updater.NeedsAdministrator):
        updater.windows_install_scope(exe, entries(), can_write=lambda f: False, is_admin=False)
    # An entry for another folder does not count.
    assert updater.windows_install_scope(exe, entries(hkcu="/elsewhere"), can_write=lambda f: True) == "/CURRENTUSER"


def test_the_publisher_name_is_what_counts_not_the_whole_subject():
    assert updater.publisher('CN=Example Ltd, O=Example, L=Paris, C=FR') == "example ltd"
    assert updater.publisher('CN="Example, Ltd", O=X') == "example, ltd"
    assert updater.publisher("O=Only Org, C=FR") == "only org" and updater.publisher("") == ""


def test_signer_policy():
    class Done:
        def __init__(self, text):
            self.stdout = text

    def runner(answers):
        return lambda command, **kw: Done(answers[command[-1]])
    old = "Valid\nCN=Example Ltd, O=Example, C=FR"
    renewed = "Valid\nCN=Example Ltd, O=Example Holdings, L=Paris, C=FR, SERIALNUMBER=123"
    updater.check_windows_signature("setup.exe", "Pulse.exe", runner({"Pulse.exe": old, "setup.exe": renewed}))
    for bad in ("Valid\nCN=Somebody Else", "NotSigned\n", "HashMismatch\nCN=Example Ltd", ""):
        with pytest.raises(ValueError, match="by hand"):                    # signed copy, unsigned/other installer
            updater.check_windows_signature("setup.exe", "Pulse.exe", runner({"Pulse.exe": old, "setup.exe": bad}))
    # Both unsigned: allowed (the digest is still required). Unsigned copy, signed installer: allowed too.
    updater.check_windows_signature("setup.exe", "Pulse.exe", runner({"Pulse.exe": "NotSigned\n", "setup.exe": "NotSigned\n"}))
    updater.check_windows_signature("setup.exe", "Pulse.exe", runner({"Pulse.exe": "NotSigned\n", "setup.exe": old}))


@pytest.mark.skipif(sys.platform == "win32", reason="runs the macOS helper with /bin/sh")
def test_the_mac_helper_takes_the_app_whatever_the_release_calls_it(tmp_path):
    for app in ("Pulse.app", "T-Play.app"):                      # a release before the rename holds T-Play.app
        out, marker = run_mac_helper(tmp_path / app, signed_old=False, new_ok=True, image_app=app)
        assert "installed" in out and marker == "new", (app, out)
    out, marker = run_mac_helper(tmp_path / "none", signed_old=False, new_ok=True, image_app="Other.app")
    assert "no app" in out and marker == "old"
