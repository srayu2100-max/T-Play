"""The player-box setup script only installs an AppImage that matches the fingerprint GitHub publishes (audit 18)."""

import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "packaging", "player-box", "setup-player-box.sh")
pytestmark = pytest.mark.skipif(sys.platform == "win32" or not (shutil.which("bash") and shutil.which("curl") and shutil.which("python3")),
                                reason="needs bash, curl and python3 (on Windows, bash is the WSL launcher)")


@pytest.fixture
def web(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield root, "http://127.0.0.1:%d" % server.server_address[1]
    server.shutdown()
    server.server_close()


def fetch(tmp_path, web, data, digest):
    root, base = web
    (root / "T-Play-Linux-x86_64.AppImage").write_bytes(data)
    asset = {"name": "T-Play-Linux-x86_64.AppImage", "browser_download_url": base + "/T-Play-Linux-x86_64.AppImage"}
    if digest is not None:
        asset["digest"] = digest
    (root / "latest.json").write_text(json.dumps({"assets": [asset]}))
    dest = tmp_path / "out" / "T-Play.AppImage"
    dest.parent.mkdir()
    env = dict(os.environ, TPLAY_BOX_SOURCE_ONLY="1", TPLAY_RELEASE_API=base + "/latest.json", NO_PROXY="127.0.0.1",
               no_proxy="127.0.0.1")
    done = subprocess.run(["bash", "-c", 'source "$1"; fetch_appimage "$2"', "x", SCRIPT, str(dest)], env=env,
                          capture_output=True, text=True, timeout=60)
    return done, dest


def test_a_matching_appimage_is_installed(tmp_path, web):
    data = b"AppImage bytes" * 100
    done, dest = fetch(tmp_path, web, data, "sha256:" + hashlib.sha256(data).hexdigest())
    assert done.returncode == 0, done.stdout + done.stderr
    assert dest.read_bytes() == data and os.access(dest, os.X_OK)


def test_a_file_that_does_not_match_leaves_nothing(tmp_path, web):
    done, dest = fetch(tmp_path, web, b"tampered", "sha256:" + "0" * 64)
    assert done.returncode != 0 and "does not match" in done.stdout
    assert not dest.exists() and os.listdir(dest.parent) == []


def test_a_release_without_a_fingerprint_is_refused(tmp_path, web):
    for digest in (None, "", "sha256:abc"):
        done, dest = fetch(tmp_path, web, b"x", digest)
        assert done.returncode != 0 and "fingerprint" in done.stdout
        assert not dest.exists()
        shutil.rmtree(dest.parent)


def test_the_script_no_longer_prints_a_password():
    text = open(SCRIPT).read()
    assert "chpasswd" not in text and "write it down" not in text and "passwd -l" in text
