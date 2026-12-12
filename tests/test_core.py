import functools
import http.server
import os
import plistlib
import sys
import threading

import pytest

from tplay import autostart
from tplay.cache import Cache, Downloader
from tplay.playlist import Track, is_downloadable, load_source, parse_playlist
from tplay.settings import Settings


def test_m3u_titles_and_relative_links():
    text = "#EXTM3U\n#EXTINF:210,Lumen Row - Paper Lanterns\nsongs/one.mp3\n\nhttps://x.test/two.flac\n"
    tracks = parse_playlist(text, "https://host.test/lists/day.m3u")
    assert [t.source for t in tracks] == ["https://host.test/lists/songs/one.mp3", "https://x.test/two.flac"]
    assert (tracks[0].artist, tracks[0].title) == ("Lumen Row", "Paper Lanterns")
    assert tracks[1].title == "two"


def test_pls_and_xspf():
    pls = "[playlist]\nFile2=b.ogg\nTitle2=Second\nFile1=http://r.test/live\nNumberOfEntries=2\n"
    tracks = parse_playlist(pls, "/music/list.pls")
    assert tracks[0].source == "http://r.test/live"
    assert (tracks[1].source, tracks[1].title) == (os.path.normpath("/music/b.ogg"), "Second")

    xspf = ('<playlist xmlns="http://xspf.org/ns/0/"><trackList><track><location>https://h.test/a.mp3</location>'
            "<title>A</title><creator>Me</creator></track></trackList></playlist>")
    (track,) = parse_playlist(xspf, "https://h.test/p.xspf")
    assert (track.source, track.title, track.artist) == ("https://h.test/a.mp3", "A", "Me")
    with pytest.raises(ValueError):
        parse_playlist('<!DOCTYPE x [<!ENTITY a "b">]><playlist/>', "p.xspf")


def test_hls_manifest_is_one_stream():
    (track,) = parse_playlist("#EXTM3U\n#EXT-X-VERSION:3\nseg1.ts\n", "https://h.test/live.m3u8")
    assert track.source == "https://h.test/live.m3u8"


def test_load_source_folder_file_and_url(tmp_path):
    (tmp_path / "b.mp3").write_bytes(b"x")
    (tmp_path / "a.flac").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    assert [t.title for t in load_source(str(tmp_path))] == ["a", "b"]
    assert load_source(str(tmp_path / "b.mp3"))[0].source == str(tmp_path / "b.mp3")
    fetched = load_source("https://h.test/x.m3u", fetch=lambda url: "one.mp3\n")
    assert fetched[0].source == "https://h.test/one.mp3"
    with pytest.raises(ValueError):
        load_source(str(tmp_path / "missing.mp3"))


def test_downloadable_only_for_media_file_links():
    assert is_downloadable(Track("https://h.test/a.mp3"))
    assert not is_downloadable(Track("https://radio.test/stream"))
    assert not is_downloadable(Track("/local/a.mp3"))


@pytest.fixture
def server(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "song.mp3").write_bytes(b"a" * 5000)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def test_cache_download_and_failure(tmp_path, server):
    cache = Cache(str(tmp_path / "cache"), 10 ** 9)
    seen = []
    path = cache.download(server + "/song.mp3", seen.append)
    assert os.path.getsize(path) == 5000 and cache.has(server + "/song.mp3") and seen[-1] == 100
    with pytest.raises(Exception):
        cache.download(server + "/missing.mp3")
    assert os.listdir(cache.directory) == [os.path.basename(path)]


def test_cache_limit_removes_least_recent_first(tmp_path):
    cache = Cache(str(tmp_path), 250)
    for age, name in enumerate(["old", "mid", "new"]):
        path = cache.path_for("http://h.test/%s.mp3" % name)
        with open(path, "wb") as f:
            f.write(b"x" * 100)
        os.utime(path, (1000 + age, 1000 + age))
    cache.enforce_limit()
    assert not cache.has("http://h.test/old.mp3")
    assert cache.has("http://h.test/mid.mp3") and cache.has("http://h.test/new.mp3")


def test_downloader_reports_done(tmp_path, server):
    cache = Cache(str(tmp_path / "cache"), 10 ** 9)
    done = threading.Event()
    results = []
    downloader = Downloader(cache, on_done=lambda url, ok: (results.append(ok), done.set()))
    assert downloader.request(server + "/song.mp3")
    assert done.wait(10) and results == [True]
    assert not downloader.request(server + "/song.mp3")


def test_settings_round_trip_and_bad_values(tmp_path):
    settings = Settings(str(tmp_path))
    settings["volume"] = 40
    settings.save()
    assert Settings(str(tmp_path))["volume"] == 40
    (tmp_path / "settings.json").write_text('{"volume": "loud", "repeat": false}')
    again = Settings(str(tmp_path))
    assert again["volume"] == 70 and again["repeat"] is False
    with pytest.raises(KeyError):
        settings["nope"] = 1


@pytest.mark.skipif(not __import__("sys").platform.startswith("win"), reason="Windows only")
def test_autostart_windows(monkeypatch):
    monkeypatch.setattr(autostart, "NAME", "T-Play-test")   # never touch a real T-Play entry
    autostart.enable(cmd=[r"C:\Program Files\T-Play\T-Play.exe", "--autoplay"])
    try:
        assert autostart.is_enabled()
    finally:
        autostart.disable()
    assert not autostart.is_enabled()


def test_windows_paths_are_not_links():
    from tplay.playlist import ext_of, is_url
    assert not is_url(r"C:\Music\song.mp3")
    assert ext_of(r"C:\Music\song.MP3") == ".mp3"


def test_autostart_mac_and_linux(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = str(tmp_path)
    cmd = ["/opt/t play/tplay", "--autoplay"]
    autostart.enable("darwin", home, cmd)
    with open(autostart.mac_plist_path(home), "rb") as f:
        plist = plistlib.load(f)
    assert plist["ProgramArguments"] == cmd and plist["RunAtLoad"] is True
    autostart.enable("linux", home, cmd)
    with open(autostart.linux_desktop_path(home)) as f:
        assert 'Exec="/opt/t play/tplay" --autoplay' in f.read()
    for platform in ("darwin", "linux"):
        assert autostart.is_enabled(platform, home)
        autostart.disable(platform, home)
        assert not autostart.is_enabled(platform, home)


def test_icy_station_and_song_from_a_radio_stream():
    """A fake Shoutcast/Icecast server sends a station name, audio, then a song-title block."""
    from tplay import icy

    class Radio(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked = self.headers.get("Icy-MetaData") == "1"
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("icy-name", "La Résidence - Spa".encode("utf-8").decode("latin-1"))
            if asked:
                self.send_header("icy-metaint", "32")
            self.end_headers()
            self.wfile.write(b"\xff" * 32)
            if asked:
                block = "StreamTitle='Sensitizer - Wuhan';".encode("utf-8")
                block += b"\0" * (-len(block) % 16)
                self.wfile.write(bytes([len(block) // 16]) + block)
            self.wfile.write(b"\xff" * 64)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Radio)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        info = icy.fetch("http://127.0.0.1:%d/stream" % httpd.server_address[1])
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert info == {"station": "La Résidence - Spa", "song": "Sensitizer - Wuhan"}
    assert icy.fetch("http://127.0.0.1:9/nothing-listens-here", timeout=2) == {}
    assert icy.fetch("rtsp://h.test/x") == {}


def test_secure_connections_trust_the_bundled_certificate_list():
    import certifi
    from tplay.net import ssl_context
    context = ssl_context()
    assert context.verify_mode == __import__("ssl").CERT_REQUIRED
    assert context.cert_store_stats()["x509_ca"] >= 100          # certifi's list is loaded
    assert certifi.where()


def test_udp_and_rtp_links_vlc_style():
    from tplay.playlist import engine_url, is_downloadable, is_url, network_link
    assert network_link("UDP", False, 1234) == "udp://@:1234"
    assert network_link("RTP", True, 5004, " 239.1.1.1 ") == "rtp://@239.1.1.1:5004"
    assert engine_url("udp://@:1234", "linux").startswith("udp://0.0.0.0:1234?overrun_nonfatal=1")
    assert engine_url("udp://@:1234", "win32") == "udp://0.0.0.0:1234?timeout=10000000"
    assert "timeout=" in engine_url("udp://@239.1.1.1:1234") and engine_url("udp://@239.1.1.1:1234").startswith(
        "udp://239.1.1.1:1234?")
    assert engine_url("rtp://@:5004") == "rtp://0.0.0.0:5004"
    assert engine_url("udp://0.0.0.0:1234?pkt_size=1316", "darwin").startswith("udp://0.0.0.0:1234?pkt_size=1316&")
    assert engine_url("https://h.test/a.mp3") == "https://h.test/a.mp3"
    assert is_url("udp://@:1234") and not is_downloadable(Track("udp://@:1234"))
    assert Track("udp://@:1234").title == "UDP stream · port 1234"
    assert Track("rtp://@239.2.2.2:5004").title == "RTP multicast 239.2.2.2:5004"
    assert load_source("udp://@:1234")[0].source == "udp://@:1234"


def test_finds_broken_startup_copy(tmp_path):
    folder = tmp_path / "Startup"
    folder.mkdir()
    (folder / "T-Play.exe").write_bytes(b"MZ")
    (folder / "T-Play (Lobby).EXE").write_bytes(b"MZ")
    (folder / "Shortcut.lnk").write_bytes(b"x")
    (folder / "OtherApp.exe").write_bytes(b"MZ")
    (folder / "T-Play.lnk").write_bytes(b"x")
    found = autostart.broken_startup_copies(str(folder))
    assert sorted(os.path.basename(p) for p in found) == ["T-Play (Lobby).EXE", "T-Play.exe"]
    (folder / "_internal").mkdir()                              # the whole app folder is there: it can start
    assert autostart.broken_startup_copies(str(folder)) == []
    assert autostart.broken_startup_copies(str(tmp_path / "nothing")) == []


def test_a_broken_startup_copy_is_set_aside(tmp_path):
    (tmp_path / "T-Play.exe").write_bytes(b"one")
    first = autostart.set_aside(str(tmp_path / "T-Play.exe"), str(tmp_path / "removed"))
    (tmp_path / "T-Play.exe").write_bytes(b"two")
    second = autostart.set_aside(str(tmp_path / "T-Play.exe"), str(tmp_path / "removed"))
    with open(first, "rb") as f1, open(second, "rb") as f2:
        assert f1.read() == b"one" and f2.read() == b"two" and first != second
    assert not (tmp_path / "T-Play.exe").exists()


def test_login_entry_is_rewritten_when_the_app_moved(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = str(tmp_path)
    old = ["/home/u/Downloads/T-Play/T-Play", "--autoplay"]
    new = ["/opt/T-Play/T-Play", "--zone", "Lobby name", "--autoplay"]
    for platform in ("darwin", "linux"):
        assert autostart.current_command(platform, home, "Lobby name") is None
        assert autostart.reconcile(platform, home, new, "Lobby name") is True      # missing: made again
        assert autostart.reconcile(platform, home, new, "Lobby name") is False     # right: left alone
        autostart.enable(platform, home, old, "Lobby name")
        assert autostart.reconcile(platform, home, new, "Lobby name") is True      # old path: rewritten
        assert autostart.current_command(platform, home, "Lobby name") == '/opt/T-Play/T-Play --zone "Lobby name" --autoplay'


def test_no_login_entry_from_the_mounted_disk_image(monkeypatch):
    assert "Applications" in autostart.unsuitable_location("/Volumes/T-Play/T-Play.app/Contents/MacOS/T-Play", "darwin")
    assert autostart.unsuitable_location("/private/var/folders/x/AppTranslocation/y/d/T-Play.app/T-Play", "darwin")
    assert autostart.unsuitable_location("/Applications/T-Play.app/Contents/MacOS/T-Play", "darwin") == ""
    assert autostart.unsuitable_location("/Volumes/x/T-Play", "linux") == ""
    monkeypatch.setattr(sys, "executable", "/Volumes/T-Play/T-Play.app/Contents/MacOS/T-Play")
    with pytest.raises(ValueError):
        autostart.enable("darwin", "/nonexistent-home")


def test_reconcile_never_writes_a_disk_image_path(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = str(tmp_path)
    good = ["/Applications/T-Play.app/Contents/MacOS/T-Play", "--autoplay"]
    autostart.enable("darwin", home, good)
    before = autostart.current_command("darwin", home)
    dmg = ["/Volumes/T-Play/T-Play.app/Contents/MacOS/T-Play", "--autoplay"]
    assert autostart.reconcile("darwin", home, dmg) is False
    assert autostart.current_command("darwin", home) == before
