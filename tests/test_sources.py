"""What Talio, the network key and the phone remote may make this computer play (tplay/sources.py)."""

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import playlist
from tplay.sources import SourcePolicy, SourceRefused, is_private_host

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


BAD = [r"\\h\s\a.mp3", "//h/s/a.mp3", r"\\?\C:\x.mp3", "file:///etc/passwd", "tplay-backup:/etc/hostname",
       "ftp://x/a.mp3", "tcp://x:1", "http://169.254.169.254/", "http://127.0.0.1:8080/x", "http://localhost/x",
       "http://[::1]/x", "http://2130706433/x", "http://0x7f.1/x", "http://10.0.0.9/x", "http://[::ffff:10.0.0.9]/x",
       "/etc/passwd", "relative/a.mp3", "concat:a|b", "data:audio/mp3;base64,AAAA", "javascript:alert(1)", "",
       "https://radio.example/a\nb"]


@pytest.mark.parametrize("source", BAD)
def test_policy_refuses(source, tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    policy = SourcePolicy(roots=[str(music)])
    assert policy.refusal(source)
    with pytest.raises(SourceRefused):
        policy.check(source)


def test_policy_allows_honest_sources(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    policy = SourcePolicy(roots=[str(music)])
    for good in ("https://radio.example/stream", "http://radio.example:8000/live.mp3", "udp://@239.1.1.1:1234",
                 "rtp://@:5004", str(music / "a.mp3"), str(music / "sub" / "b.mp3")):
        assert policy.refusal(good) == "", good
    assert policy.refusal(str(music / ".." / "x.mp3"))                       # no way out with ..
    (tmp_path / "secret").mkdir()
    (music / "link").symlink_to(tmp_path / "secret")
    assert policy.refusal(str(music / "link" / "x.mp3"))                      # nor through a symbolic link
    assert not is_private_host("radio.example") and is_private_host("192.168.1.5")


def test_what_is_already_set_up_here_stays_allowed():
    policy = SourcePolicy(known=["http://192.168.1.5:8000/live", r"\\nas\music\a.mp3", "rtsp://cam.example/x"])
    assert policy.ok("http://192.168.1.5:8000/live") and policy.ok(r"\\nas\music\a.mp3")
    assert policy.ok("rtsp://cam.example/x")
    assert not policy.ok("http://192.168.1.6:8000/live") and not policy.ok(r"\\nas\music\b.mp3")
    assert not policy.ok("file:///x") and SourcePolicy(known=["file:///x"]).refusal("file:///x")
    assert SourcePolicy(allow_private=True).ok("http://192.168.1.6:8000/live")
    assert not SourcePolicy(strict=False).ok(r"\\nas\share\a.mp3")           # an imported file may not name shares
    assert SourcePolicy(strict=False).ok("/home/me/a.mp3")


def test_remote_commands_cannot_play_unsafe_sources(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        for source in BAD[:-1]:
            if not source:
                continue
            for action in ("announce", "play_stream"):
                before = (list(win.player.played), list(getattr(win.player, "announced", [])))
                with pytest.raises(Exception):
                    win.run_talio_command(action, source)
                with pytest.raises(Exception):
                    win.control_command(action, source)
                assert (list(win.player.played), list(getattr(win.player, "announced", []))) == before, source
        win.run_talio_command("play_stream", "https://radio.example/stream")
        assert win.player.played[-1].startswith("https://radio.example/stream")
        win.run_talio_command("announce", str(tmp_path / "Lobby-a.mp3"))         # a folder this computer already uses
        assert win.player.announced[-1][0] == str(tmp_path / "Lobby-a.mp3")
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_talio_settings_drop_unsafe_sources(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        mine = str(tmp_path / "Lobby-a.mp3")
        tracks = [{"source": s} for s in (r"\\h\s\a.mp3", "tplay-backup:/etc/hostname", "ftp://x/a.mp3",
                                          "http://169.254.169.254/x.mp3", "file:///etc/passwd", "/etc/passwd",
                                          "https://radio.example/ok.mp3", mine)]
        win.apply_talio_config({"fallback_folder": r"\\h\s", "playlists": {"Bad": tracks},
                                "schedule": [{"id": 5, "kind": "stream", "source": "tcp://x:1", "days": [0],
                                              "start": "09:00", "end": "10:00"},
                                             {"id": 6, "kind": "folder", "source": "/etc", "days": [0],
                                              "start": "09:00", "end": "10:00"}],
                                "announcements": [{"id": 1, "source": r"\\h\s\a.mp3", "days": [0], "times": ["09:00"]}],
                                "stream_low_links": {"https://radio.example/s": "http://10.0.0.1/low"},
                                "email_to": "owner@example.com"}, "v9")
        s = win.settings
        assert s["fallback_folder"] == ""
        assert [t["source"] for t in s["playlists"]["Bad"]] == ["https://radio.example/ok.mp3", mine]
        assert s["schedule"] == [] and s["announcements"] == [] and s["stream_low_links"] == {}
        assert len(win.talio_refused) >= 8 and s["email_to"] == "owner@example.com"
        # Echoing a playlist this computer already has (a NAS share set up here) is not a change.
        s["playlists"]["Nas"] = [{"source": r"\\nas\music\a.mp3"}]
        win.apply_talio_config({"playlists": {"Nas": [{"source": r"\\nas\music\a.mp3"}]}}, "v10")
        assert s["playlists"]["Nas"] == [{"source": r"\\nas\music\a.mp3"}] and win.talio_refused == []
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_set_plan_from_a_controller_drops_unsafe_sources(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        items = [{"id": 1, "kind": "stream", "source": "ftp://x/a", "days": [0], "start": "09:00", "end": "10:00"},
                 {"id": 2, "kind": "stream", "source": "https://radio.example/s", "days": [0], "start": "10:00",
                  "end": "11:00"}]
        plan = win.control_command("set_plan", {"schedule": items})
        assert [i["id"] for i in plan["schedule"]] == [2] and plan["refused"]
        plan = win.control_command("set_plan", {"schedule": items[:1]})
        assert plan["schedule"] == [] and plan["refused"]
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_web_playlists_cannot_name_local_files_or_shares():
    base = "https://radio.example/list.m3u"
    m3u = "\n".join(["/etc/passwd", "C:\\Users\\me\\x.mp3", "\\\\host\\share\\x.mp3", "file:///home/u/s.mp3",
                     "ftp://x/a.mp3", "rel/one.mp3", "https://cdn.example/two.mp3", "//cdn2.example/three.mp3"])
    got = [t.source for t in playlist.parse_m3u(m3u, base)]
    assert got == ["https://radio.example/etc/passwd", "https://radio.example/rel/one.mp3",
                   "https://cdn.example/two.mp3", "https://cdn2.example/three.mp3"]
    pls = "[playlist]\nFile1=/etc/passwd\nFile2=\\\\h\\s\\x.mp3\nFile3=http://a.example/s\nFile4=D:\\m.mp3\n"
    assert [t.source for t in playlist.parse_pls(pls, base)] == ["https://radio.example/etc/passwd",
                                                                "http://a.example/s"]
    xspf = ('<playlist xmlns="http://xspf.org/ns/0/"><trackList><track><location>file:///home/user/secret.mp3'
            '</location></track><track><location>https://a.example/x.mp3</location></track></trackList></playlist>')
    assert [t.source for t in playlist.parse_xspf(xspf, base.replace(".m3u", ".xspf"))] == ["https://a.example/x.mp3"]
    # A list the owner opened from a local file may still point at local files.
    assert [t.source for t in playlist.parse_m3u("/music/a.mp3", "/home/me/list.m3u")] == ["/music/a.mp3"]


def test_a_backup_source_only_opens_this_computers_recordings(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        (tmp_path / "hostname").write_bytes(b"x")
        win.backup_of = None
        assert win.open_backup_piece("tplay-backup:" + str(tmp_path / "hostname")) is None
        assert win.open_backup_piece("tplay-backup:/etc/hostname") is None
    finally:
        win.quitting = True
        win.control.close()
        win.close()
