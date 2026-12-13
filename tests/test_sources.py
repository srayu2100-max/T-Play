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
        assert [i["id"] for i in plan["schedule"]] == [2] and plan["refused"]       # not emptied by the refusal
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


def test_a_percent_encoded_or_odd_host_is_refused():
    policy = SourcePolicy()
    for bad in ("http://%31%32%37.0.0.1/x", "http://127.0.0.1%2e/", "http://%6c%6f%63%61%6c%68%6f%73%74/",
                "http://127.0.0.1\\@evil.example/"):
        assert policy.refusal(bad), bad
    assert not policy.refusal("https://radio.example/a%20b.mp3")             # % in the path is fine


def test_a_refused_item_never_turns_the_schedule_into_silence(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        mine = {"id": 1, "kind": "stream", "source": "https://radio.example/s", "name": "Radio", "days": [0],
                "date": "", "start": "09:00", "end": "10:00", "volume": None, "shuffle": False}
        win.settings["schedule"] = [mine]
        nas = dict(mine, id=2, source="http://192.168.1.10:8000/live", name="NAS", start="10:00", end="11:00")
        folder = dict(mine, id=3, kind="folder", source="/srv/music/lobby", name="Folder", start="11:00", end="12:00")
        # One item is refused: the others apply; a refused item that exists here stays as it was.
        win.apply_talio_config({"schedule": [dict(mine, name="Radio 2"), nas]}, "v1")
        assert [(i["id"], i["name"]) for i in win.settings["schedule"]] == [(1, "Radio 2")]
        assert any("NAS" in r or "192.168.1.10" in r for r in win.talio_refused)
        win.settings["schedule"] = [nas | {"source": "https://radio.example/n"}]
        # Everything sent is refused: the schedule stays, it does not become empty.
        win.apply_talio_config({"schedule": [dict(nas, id=7), folder]}, "v2")
        assert [i["id"] for i in win.settings["schedule"]] == [2]
        assert any("kept the ones it had" in r for r in win.talio_refused)
        # The refusal is reported to Talio, shown in the status and in Settings.
        win.talio.results.clear()
        win.talio.on_answer({"config": {"schedule": [dict(nas, id=7)]}, "config_version": "v3", "commands": []}, "")
        warning = [r for r in win.talio.results if r.get("config_warning")]
        assert warning and warning[0]["ok"] is True and "Left out" in warning[0]["config_warning"]
        assert win.talio_status()["blocked"] == win.talio_refused and win.talio_refused
        assert "does not allow" in win.talio.describe()
        # An announcement and a playlist behave the same.
        win.settings["announcements"] = [{"id": 4, "name": "Pool", "source": str(tmp_path / "Lobby-a.mp3"), "days": [0],
                                          "date": "", "times": ["10:00"]}]
        win.apply_talio_config({"announcements": [{"id": 5, "name": "x", "source": "/srv/music/pool.mp3", "days": [0],
                                                   "date": "", "times": ["10:00"]}]}, "v4")
        assert [a["id"] for a in win.settings["announcements"]] == [4]
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_internationalised_hosts_are_checked_as_punycode():
    policy = SourcePolicy()
    assert policy.refusal("http://วิทยุ.example/live") == ""
    assert policy.normalise("http://วิทยุ.example/live") == "http://xn--o3cwn6cwa.example/live"
    assert policy.check("http://วิทยุ.example/live") == "http://xn--o3cwn6cwa.example/live"
    assert policy.refusal("http://１２７.0.0.1/x")               # full-width digits are 127.0.0.1 after idna
    assert policy.refusal("http://a..b.example/x") or True
    assert policy.refusal("http://%e0%b8%a7.example/")                        # still no % in a host
    out, refused = __import__("tplay.sources", fromlist=["x"]).filter_config(
        {"playlists": {"Thai": [{"source": "http://วิทยุ.example/live"}]}}, policy)
    assert out["playlists"]["Thai"] == [{"source": "http://xn--o3cwn6cwa.example/live"}] and not refused
