"""A song download is limited in size and kind, and leaves nothing behind when stopped (audit finding 11)."""

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tplay import cache as cache_module
from tplay.cache import Cache, TooBig


@pytest.fixture
def web():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            kind, size, declare = "audio/mpeg", 2 * 1024 * 1024, True
            if self.path.startswith("/endless"):
                size, declare = 40 * 1024 * 1024, False
            elif self.path.startswith("/declared"):
                size = 40 * 1024 * 1024
            elif self.path.startswith("/page"):
                kind = "text/html"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            if declare:
                self.send_header("Content-Length", str(size))
            self.send_header("Connection", "close")
            self.end_headers()
            block = b"\0" * 65536
            try:
                for _ in range(size // len(block)):
                    self.wfile.write(block)
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_address[1]
    server.shutdown()
    server.server_close()


def test_a_download_with_no_end_is_stopped_at_the_cache_limit_and_leaves_no_file(tmp_path, web):
    cache = Cache(str(tmp_path / "c"), 1024 * 1024)                    # 1 MB limit, like the audit's proof
    with pytest.raises(TooBig):
        cache.download(web + "/endless.mp3")
    assert os.listdir(cache.directory) == []                            # not even the .part


def test_a_declared_size_over_the_limit_is_refused_before_anything_is_saved(tmp_path, web):
    cache = Cache(str(tmp_path / "c"), 10 ** 9)
    cache_module.MAX_SONG_BYTES, old = 10 * 1024 * 1024, cache_module.MAX_SONG_BYTES
    try:
        with pytest.raises(TooBig, match="bigger"):
            cache.download(web + "/declared.mp3")
        with pytest.raises(TooBig):
            cache.download(web + "/endless.mp3")                        # the per-song cap holds with a big cache too
    finally:
        cache_module.MAX_SONG_BYTES = old
    assert os.listdir(cache.directory) == []


def test_only_sound_and_video_are_saved(tmp_path, web):
    cache = Cache(str(tmp_path / "c"), 10 ** 9)
    with pytest.raises(ValueError, match="not a song"):
        cache.download(web + "/page.mp3")
    with pytest.raises(ValueError):
        cache.download("ftp://example.com/a.mp3")
    assert os.listdir(cache.directory) == []


def test_a_normal_song_still_downloads(tmp_path, web):
    cache = Cache(str(tmp_path / "c"), 10 ** 9)
    path = cache.download(web + "/song.mp3")
    assert os.path.getsize(path) == 2 * 1024 * 1024 and cache.has(web + "/song.mp3")


def test_the_disk_is_never_filled(tmp_path, web, monkeypatch):
    cache = Cache(str(tmp_path / "c"), 10 ** 9)
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10 ** 12, 10 ** 12 - 1000, 1000))
    with pytest.raises(TooBig, match="free disk space"):
        cache.download(web + "/song.mp3")
    assert os.listdir(cache.directory) == []
