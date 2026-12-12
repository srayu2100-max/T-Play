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


def release(tag="v9.9.9", names=("T-Play-Windows-Setup.exe", "T-Play-macOS.dmg", "T-Play-Linux.tar.gz"), **extra):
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
    for platform, name in (("win32", "T-Play-Windows-Setup.exe"), ("darwin", "T-Play-macOS.dmg"),
                           ("linux", "T-Play-Linux.tar.gz")):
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
    exe = tmp_path / "T-Play.exe"
    exe.write_text("x")
    assert updater.install_kind(str(exe), "win32", frozen=True) is None   # portable zip
    (tmp_path / "unins000.exe").write_text("x")
    assert updater.install_kind(str(exe), "win32", frozen=True) == "setup"
    assert updater.install_kind("/Applications/T-Play.app/Contents/MacOS/T-Play", "darwin", frozen=True) == "app"
    assert updater.app_bundle("/Applications/T-Play.app/Contents/MacOS/T-Play") == os.path.abspath(
        "/Applications/T-Play.app")
    assert updater.install_kind("/opt/T-Play/T-Play", "linux", frozen=True) == "folder"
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
    data = b"new T-Play" * 1000
    (web / "T-Play-Linux.tar.gz").write_bytes(data)
    good = updater.Update("9.9.9", base + "/T-Play-Linux.tar.gz", "T-Play-Linux.tar.gz", len(data),
                          "sha256:" + hashlib.sha256(data).hexdigest(), base)
    path = updater.download(good, str(tmp_path / "dl"))
    assert Path(path).read_bytes() == data
    bad = updater.Update("9.9.9", good.url, good.name, len(data), "sha256:" + "0" * 64, base)
    with pytest.raises(ValueError, match="fingerprint"):
        updater.download(bad, str(tmp_path / "dl2"))
    assert os.listdir(tmp_path / "dl2") == []
    short = updater.Update("9.9.9", good.url, good.name, len(data) + 5, "", base)
    with pytest.raises(ValueError, match="incomplete"):
        updater.download(short, str(tmp_path / "dl3"))


def test_check_reads_a_release_feed(monkeypatch, server):
    import json
    web, base = server
    (web / "release.json").write_text(json.dumps(release()))
    monkeypatch.setenv("TPLAY_UPDATE_API", base + "/release.json")
    monkeypatch.setenv("TPLAY_PRETEND_VERSION", "0.0.1")
    assert updater.check(platform="linux").name == "T-Play-Linux.tar.gz"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the Linux / macOS helper is a shell script")
def test_linux_helper_replaces_the_folder(tmp_path):
    """The real helper script: waits for T-Play to quit, swaps in the new folder, keeps settings elsewhere."""
    installed = tmp_path / "apps" / "T-Play"
    installed.mkdir(parents=True)
    (installed / "T-Play").write_text("#!/bin/sh\necho old\n")
    os.chmod(installed / "T-Play", 0o755)
    (installed / "OLD_FILE").write_text("x")

    new = tmp_path / "build" / "T-Play"
    new.mkdir(parents=True)
    (new / "T-Play").write_text("#!/bin/sh\necho new\n")
    os.chmod(new / "T-Play", 0o755)
    archive = tmp_path / "T-Play-Linux.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(new, arcname="T-Play")

    running = subprocess.Popen(["sleep", "1"])                  # stands in for the T-Play that is quitting
    log = updater.install(str(archive), "folder", executable=str(installed / "T-Play"), relaunch=False,
                          log_folder=str(tmp_path), pid=running.pid)
    running.wait()
    for _ in range(100):
        if os.path.exists(log) and "installed" in Path(log).read_text():
            break
        time.sleep(0.1)
    assert "installed" in Path(log).read_text()
    assert subprocess.run([str(installed / "T-Play")], capture_output=True, text=True).stdout.strip() == "new"
    assert not (installed / "OLD_FILE").exists()
    assert sorted(os.listdir(tmp_path / "apps")) == ["T-Play"]   # no leftovers


def test_linux_package_kinds(tmp_path, monkeypatch):
    image = tmp_path / "T-Play.AppImage"
    image.write_bytes(b"old")
    monkeypatch.setenv("APPIMAGE", str(image))
    assert updater.install_kind("/tmp/.mount_x/T-Play", "linux", frozen=True) == "appimage"
    monkeypatch.delenv("APPIMAGE")
    assert updater.install_kind("/opt/t-play/T-Play", "linux", frozen=True) in ("deb", "folder")
    assert updater.asset_name("linux", "appimage") == "T-Play-Linux-x86_64.AppImage"
    assert updater.asset_name("linux", "deb") == "T-Play-Linux-amd64.deb"
    assert updater.asset_name("linux") == "T-Play-Linux.tar.gz"
    assert not updater.installs_silently("deb") and updater.installs_silently("appimage")
    release = {"tag_name": "v99.0", "assets": [
        {"name": n, "browser_download_url": "https://github.com/x/" + n, "size": 1}
        for n in ("T-Play-Linux.tar.gz", "T-Play-Linux-x86_64.AppImage", "T-Play-Linux-amd64.deb")]}
    assert updater.check(release, "linux", "appimage").name == "T-Play-Linux-x86_64.AppImage"
    assert updater.check(release, "linux", "deb").name == "T-Play-Linux-amd64.deb"


@pytest.mark.skipif(sys.platform == "win32", reason="shell helper")
def test_appimage_helper_replaces_the_file(tmp_path):
    import subprocess
    target, new = tmp_path / "T-Play.AppImage", tmp_path / "download.AppImage"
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
        url = "http://127.0.0.1:%d/T-Play-Windows-Setup.exe" % server.server_address[1]
        update = updater.Update("9.9.9", url, "T-Play-Windows-Setup.exe", len(data),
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
    url = "https://github.com/x/releases/download/v9/T-Play-Windows-Setup.exe"
    update = updater.Update("9.9.9", url, "T-Play-Windows-Setup.exe", 10, "", url)
    original = urllib.request.urlopen
    urllib.request.urlopen = refuse
    try:
        with pytest.raises(OSError, match="kept dropping"):
            updater.download(update, str(tmp_path / "dl"), attempts=3, wait=lambda _s: None)
    finally:
        urllib.request.urlopen = original
