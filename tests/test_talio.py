"""Talio Enterprise Suite connection, against a pretend Talio server."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import talio
from tplay.settings import Settings

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeTalio:
    def __init__(self, answer=None):
        """answer: a fixed answer for any device key (a new T-Play joining); else only "DEV-1" is known."""
        self.received, self.answers, self.answer = [], [], answer
        self.fail = None                 # (status, body): answer every request with this error
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if fake.fail:
                    fake.received.append(body)
                    data = json.dumps(fake.fail[1]).encode()
                    self.send_response(fake.fail[0])
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                known = fake.answer is not None or self.headers.get("Authorization") == "Bearer DEV-1"
                if self.path != "/api/sync" or not known:
                    self.send_response(401)
                    self.end_headers()
                    return
                fake.received.append(body)
                answer = fake.answers.pop(0) if fake.answers else fake.answer or {"config": None, "commands": []}
                data = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/api" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def wait(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if check():
            return True
        time.sleep(0.02)
    return False


def test_talio_sets_config_and_runs_commands(qapp, tmp_path):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        stream = {"source": "http://muxu.mewstream.com:8090/stream", "title": "Lobby radio"}
        fake.answers.append({
            "config_version": "v7",
            "config": {"playlists": {"Talio lobby": [stream], "bad": "x"}, "max_volume": 70, "volume": 65,
                       "schedule_on": True, "network_key": "STOLEN", "audio_output": "x"},
            "commands": [{"id": "c1", "action": "play_playlist", "value": "Talio lobby"},
                         {"id": "c2", "action": "volume", "value": 90},
                         {"id": "c3", "action": "format_disk"}],
            "poll_seconds": 60})
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        win.talio.restart()
        win.talio.sync_now()
        assert wait(lambda: win.settings["talio_config_version"] == "v7")
        first = fake.received[0]
        assert first["device"]["zone"] == "Lobby" and first["status"]["zone"] == "Lobby"
        assert first["config_version"] == ""
        s = win.settings
        assert "Talio lobby" in s["playlists"] and "bad" not in s["playlists"]
        assert s["max_volume"] == 70 and s["network_key"] == "TEST-KEY"
        assert s["audio_output"] == "x"                                 # not connected: plays on the default
        assert win.queue[0].source == stream["source"]                 # command ran
        assert win.volume.value() == 70                                 # 90 asked, limit 70
        assert win.talio.timer.interval() == 60000
        win.talio.sync_now()                                            # results go back with the next sync
        assert wait(lambda: len(fake.received) == 2)
        results = {r["id"]: r for r in fake.received[1]["results"]}
        assert results["c1"]["ok"] and results["c2"]["ok"] and not results["c3"]["ok"]
        assert fake.received[1]["config_version"] == "v7"
        assert wait(lambda: win.talio.results == [])
        assert "Connected" in win.talio.describe()
    finally:
        win.quitting = True
        win.talio.timer.stop()
        win.control.close()
        win.close()
        fake.close()


def test_wrong_token_and_no_server(qapp, tmp_path):
    fake = FakeTalio()
    try:
        with pytest.raises(PermissionError):
            talio.sync(fake.url, "WRONG", {})
        with pytest.raises(RuntimeError):
            talio.sync("http://127.0.0.1:1/api", "DEV-1", {}, timeout=3)
    finally:
        fake.close()


def test_token_is_not_exported(tmp_path):
    settings = Settings(str(tmp_path))
    settings.update({"talio_token": "secret", "talio_on": True})
    data = settings.export_data()
    assert "talio_token" not in data and data["talio_on"] is True


def test_plays_are_sent_and_closing_is_announced(qapp, tmp_path):
    fake = FakeTalio()
    win = make_window(tmp_path, "Spa")
    try:
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        win.play_index(0)
        win.play_index(1)
        assert len(win.talio.plays) == 2
        win.talio.sync_now()
        assert wait(lambda: len(fake.received) == 1 and win.talio.plays == [])
        sent = fake.received[0]
        assert sent["event"] == "running" and [p["reason"] for p in sent["plays"]] == ["by hand", "by hand"]
        win.talio.goodbye()                                              # on quit
        assert fake.received[-1]["event"] == "shutdown"
    finally:
        win.quitting = True
        win.talio.timer.stop()
        win.control.close()
        win.close()
        fake.close()


def test_only_https_except_this_computer():
    assert talio.secure("talio.example.com/api") == "https://talio.example.com/api"
    assert talio.secure("http://talio.example.com/api") == "https://talio.example.com/api"
    assert talio.secure("http://127.0.0.1:8000/api") == "http://127.0.0.1:8000/api"


def test_old_default_address_goes_to_the_real_one(monkeypatch):
    seen = []
    class Opener:
        def open(self, req, timeout=0):
            seen.append(req.full_url)
            raise OSError("stop")
    monkeypatch.setattr(talio.urllib.request, "build_opener", lambda *a: Opener())
    monkeypatch.delenv("TPLAY_NO_TALIO")              # nothing leaves: the opener above stops it
    try:
        talio.sync(talio.OLD_DEFAULT_URL, "tok", {})
    except Exception:
        pass
    assert seen and seen[0] == talio.DEFAULT_URL + "/sync"


def test_a_new_tplay_joins_by_itself_and_waits_for_approval(qapp, tmp_path):
    fake = FakeTalio({"pending": True, "detail": "Waiting for approval"})
    win = make_window(tmp_path, "Pool")
    try:
        assert win.settings["talio_on"] is True                       # on from the start
        win.settings.update({"talio_token": "", "talio_url": fake.url})
        win.talio.restart()
        token = win.settings["talio_token"]
        assert token.startswith("tp_") and len(token) > 40            # T-Play made its own key
        assert wait(lambda: len(fake.received) >= 1 and win.talio.pending)
        assert fake.received[0]["device"]["zone"] == "Pool"
        assert "Waiting for approval" in win.talio.describe()
        win.play_index(0)
        fake.answer = {"commands": [{"id": "c1", "action": "pause"}], "poll_seconds": 30}   # approved in Talio
        win.talio.sync_now()
        assert wait(lambda: not win.talio.pending and not win.player.is_playing())
        assert win.settings["talio_token"] == token                    # the same key, now approved
    finally:
        win.quitting = True
        win.talio.timer.stop()
        win.control.close()
        win.close()
        fake.close()


def test_tests_never_join_the_real_talio(qapp, tmp_path):
    win = make_window(tmp_path, "Spa")
    try:
        win.settings.update({"talio_token": "", "talio_url": talio.DEFAULT_URL})
        win.talio.restart()
        assert win.settings["talio_token"] == "" and not win.talio.timer.isActive()
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_talio_controls_everything_in_the_app_but_not_the_computer(qapp, tmp_path):
    """Owner, 8 Dec 2026: the web app has full control of the app (not the computer, not its secrets)."""
    fake = FakeTalio()
    win = make_window(tmp_path, "Bar")
    try:
        win.queue = [talio_track("http://example.com/a.mp3", "Song A"), talio_track("http://example.com/b.mp3", "Song B")]
        fake.answers.append({
            "config_version": "v2",
            "config": {"shuffle": True, "repeat": False, "offline": False, "cache_limit_gb": 20, "download_ahead": 5,
                       "auto_update": False, "autoplay_on_start": False, "noise_range": 25, "email_on": True,
                       "email_to": "gm@example.com", "daily_report_on": True, "daily_report_time": "08:30",
                       "outlet_name": "Pool", "business_name": "Talio Hotel",
                       # refused: out of range, wrong time, the computer, secrets
                       "crossfade_s": 99, "download_ahead_x": 1, "start_at_login": True, "staff_pin": "1234",
                       "smtp_password": "x", "telegram_token": "x", "talio_url": "https://evil.example"},
            "commands": [{"id": "a", "action": "repeat", "value": True}, {"id": "b", "action": "play_track", "value": 1},
                         {"id": "c", "action": "play_track", "value": 9}]})
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        win.talio.restart()
        win.talio.sync_now()
        assert wait(lambda: win.settings["talio_config_version"] == "v2")
        s = win.settings
        assert s["shuffle"] and s["repeat"] and not s["offline"] and s["cache_limit_gb"] == 20
        assert s["download_ahead"] == 5 and not s["auto_update"] and s["noise_range"] == 25
        assert s["email_to"] == "gm@example.com" and s["daily_report_time"] == "08:30" and s["outlet_name"] == "Pool"
        assert win.cache.limit_bytes == 20 * 1024 ** 3                 # settings take effect, not only saved
        assert win.shuffle_button.isChecked() and win.repeat_button.isChecked()
        assert s["crossfade_s"] != 99 and not s["start_at_login"] and s["staff_pin"] == ""
        assert s["smtp_password"] == "" and s["telegram_token"] == "" and s["talio_url"] == fake.url
        assert win.current == 1                                         # play_track 1 ran
        win.talio.sync_now()
        assert wait(lambda: len(fake.received) == 2)
        results = {r["id"]: r for r in fake.received[1]["results"]}
        assert results["a"]["ok"] and results["b"]["ok"] and not results["c"]["ok"]
        status = fake.received[1]["status"]
        assert "queue" not in status                                   # unchanged since the first sync: not sent again
        assert [q["title"] for q in fake.received[0]["status"]["queue"]] == ["Song A", "Song B"]
        assert status["queue_size"] == 2 and status["current"] == 1
        assert status["shuffle"] is True and status["repeat"] is True and isinstance(status["outputs"], list)
        reported = status["settings"]
        assert reported["email_to"] == "gm@example.com" and reported["cache_limit_gb"] == 20
        assert "staff_pin" not in reported and "smtp_password" not in reported and "talio_token" not in reported
    finally:
        win.quitting = True
        win.talio.timer.stop()
        if win.control:
            win.control.close()
        win.close()
        fake.close()


def talio_track(source, title):
    from tplay.ui import Track
    return Track(source, title)


def test_tests_and_app_checks_never_reach_the_real_talio(monkeypatch):
    opened = []
    monkeypatch.setattr(talio.urllib.request, "build_opener", lambda *a: opened.append(1))
    with pytest.raises(ConnectionError):
        talio.sync(talio.DEFAULT_URL, "tok", {})
    assert opened == []


def test_a_join_code_joins_the_location_and_takes_its_names(qapp, tmp_path):
    """Each business in its own box (8 Dec 2026): the location's join code is sent, and the business and location
    names Talio has for the zone are shown in T-Play too."""
    assert talio.clean_code(" k7qf 2m9x ") == "K7QF-2M9X"
    fake = FakeTalio({"commands": [], "joined": {"business": "Riverside Hotel", "location": "Main building"},
                      "place": {"business": "Riverside Hotel", "location": "Main building"}})
    win = make_window(tmp_path, "Pool")
    try:
        win.settings.update({"talio_token": "", "talio_url": fake.url, "talio_join_code": "K7QF-2M9X",
                             "business_name": "typed by hand", "outlet_name": "", "setup_done": False})
        win.talio.restart()
        assert wait(lambda: len(fake.received) >= 1 and win.settings["business_name"] == "Riverside Hotel")
        assert fake.received[0]["device"]["join_code"] == "K7QF-2M9X"
        assert win.settings["outlet_name"] == "Main building" and win.settings["setup_done"] is True
        assert Settings(win.settings.directory)["business_name"] == "Riverside Hotel"      # saved
    finally:
        win.quitting = True
        win.talio.timer.stop()
        win.control.close()
        win.close()
        fake.close()


def test_no_join_code_is_sent_without_one(tmp_path):
    s = Settings(str(tmp_path))
    assert "join_code" not in talio.device_info(s, "Lobby")
    s["talio_join_code"] = "ABCD-EFGH"
    assert talio.device_info(s, "Lobby")["join_code"] == "ABCD-EFGH"


def test_bad_schedule_from_talio_is_dropped(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        good = {"id": 1, "kind": "playlist", "source": "Evening lounge", "days": [0], "date": "", "start": "09:00",
                "end": "10:00"}
        bad = [{"id": "abc", "kind": "playlist", "source": "x", "days": None, "date": "", "start": "09:00", "end": "10:00"},
               {"id": 2, "kind": "playlist", "source": "x", "days": None, "date": "2026-12-24", "start": "09:00", "end": "10:00"},
               {"id": 3, "kind": "playlist", "source": "x", "days": "0,1", "start": "07:75", "end": "10:00"}, 5, None]
        jingle = str(tmp_path / "a.mp3")                  # in a folder this computer already uses (see tplay/sources.py)
        ann = [{"id": 1, "source": jingle, "days": None, "times": None}, {"id": 2, "source": jingle, "days": [1], "times": ["08:00"]}]
        win.apply_talio_config({"schedule": [good] + bad, "announcements": ann,
                                "hours": {"0": ["07:75", "23:00"], "1": ["08:00", "22:00"], "2": 5}}, "v2")
        ids = [i["id"] for i in win.settings["schedule"]]
        assert ids == [1, 2]                              # the one-off with null days is kept; the others are dropped
        assert [a["id"] for a in win.settings["announcements"]] == [2]
        assert win.settings["hours"]["0"] is None and win.settings["hours"]["1"] == ["08:00", "22:00"]
        win.run_schedule(force=True)                      # does not raise
        win.run_announcements()
        win.schedule_summary() if hasattr(win, "schedule_summary") else None
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def stop(win, fake):
    win.quitting = True
    win.talio.timer.stop()
    win.control.close()
    win.close()
    fake.close()


def test_wrong_join_code_is_reported_and_not_resent(qapp, tmp_path):
    fake = FakeTalio()
    fake.fail = (403, {"join_error": True})
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "tp_new", "talio_url": fake.url,
                             "talio_join_code": "ABCD-EFGH"})
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "join_code")
        assert "join code" in win.talio.describe().lower() and "Refused" not in win.talio.describe()
        assert fake.received[0]["device"]["join_code"] == "ABCD-EFGH"
        win.talio.sync_now()
        assert wait(lambda: len(fake.received) == 2 and not win.talio.busy)    # the answer is handled, not only sent
        assert "join_code" not in fake.received[1]["device"]                  # not sent again
        win.settings["talio_join_code"] = "WXYZ-2345"                          # the user typed another one
        win.talio.sync_now()
        assert wait(lambda: len(fake.received) == 3 and not win.talio.busy)
        assert fake.received[2]["device"]["join_code"] == "WXYZ-2345"
    finally:
        stop(win, fake)


def test_refused_backs_off(qapp, tmp_path):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "WRONG", "talio_url": fake.url})
        win.talio.timer.start(talio.POLL_SECONDS * 1000)
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "refused")
        assert win.talio.timer.interval() == talio.REFUSED_POLL_SECONDS * 1000 > talio.POLL_SECONDS * 1000
        assert "Join again" in win.talio.describe()
        win.settings["talio_token"] = "DEV-1"                                  # an administrator approves it
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "")
        assert win.talio.timer.interval() == talio.POLL_SECONDS * 1000
    finally:
        stop(win, fake)


def test_join_again_makes_new_token(qapp, tmp_path):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "WRONG", "talio_url": fake.url})
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "refused")
        win.talio.join_again()
        assert win.settings["talio_token"].startswith("tp_") and win.settings["talio_token"] != "WRONG"
        assert win.talio.error_kind == "" and win.talio.timer.interval() == talio.POLL_SECONDS * 1000
    finally:
        stop(win, fake)


def test_the_settings_dialog_follows_the_connection(qapp, tmp_path):
    from tplay.ui import SettingsDialog
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "WRONG", "talio_url": fake.url})
        dialog = SettingsDialog(win.settings, win)
        dialog.refresh_talio_state()
        assert dialog.talio_join_again.isHidden()
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "refused")
        dialog.refresh_talio_state()                      # (the dialog's own timer does this every 2 seconds)
        assert "Refused" in dialog.talio_state.text() or "did not accept" in dialog.talio_state.text()
        assert not dialog.talio_join_again.isHidden()
        dialog.talio_refresh.stop()
        dialog.deleteLater()
    finally:
        stop(win, fake)


def test_unchanged_settings_are_not_resent(qapp, tmp_path):
    win = make_window(tmp_path, "Lobby")
    try:
        first = win.talio.body()
        assert "settings" in first["status"] and "queue" in first["status"] and "log" in first["status"]
        second = win.talio.body()
        assert "settings" not in second["status"] and "queue" not in second["status"]
        assert second["status"]["queue_size"] == 2 and second["status"]["zone"] == "Lobby"
        win.settings["crossfade_s"] = 5
        third = win.talio.body()
        assert third["status"]["settings"]["crossfade_s"] == 5 and "queue" not in third["status"]
        win.talio.want = {"queue"}                                            # Talio asks for the queue
        assert "queue" in win.talio.body()["status"]
        win.talio.sent[("settings")] = ("old", time.time() - talio.REPORT_EVERY_S - 1)   # sent a long time ago
        assert "settings" in win.talio.body()["status"]
        win.talio.on_answer(None, "Could not reach Talio", "")              # a failed sync: send all again
        assert "settings" in win.talio.body()["status"]
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_commands_still_run_when_config_fails(qapp, tmp_path, monkeypatch):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        def broken(*a, **k):
            raise RuntimeError("settings could not be applied")
        monkeypatch.setattr(win, "apply_talio_config", broken)
        fake.answers.append({"config_version": "v9", "config": {"max_volume": 70},
                             "commands": [{"id": "c1", "action": "volume", "value": 33}]})
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        win.talio.sync_now()
        assert wait(lambda: win.volume.value() == 33)
        results = {r["id"]: r for r in win.talio.results}
        assert results["c1"]["ok"] and not results["config"]["ok"] and "settings could not" in results["config"]["config_error"]
    finally:
        stop(win, fake)


def test_a_failed_backup_does_not_stop_talios_settings(qapp, tmp_path, monkeypatch):
    from tplay import backup
    win = make_window(tmp_path, "Lobby")
    try:
        def full_disk(*a, **k):
            raise OSError("disk full")
        monkeypatch.setattr(backup, "make", full_disk)
        taken = win.apply_talio_config({"max_volume": 61}, "v3")
        assert "max_volume" in taken and win.settings["max_volume"] == 61
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_talio_schedule_survives_failed_save(qapp, tmp_path, monkeypatch):
    win = make_window(tmp_path, "Lobby")
    try:
        item = {"id": 7, "kind": "playlist", "source": "Evening lounge", "name": "From Talio", "days": [0, 1, 2, 3, 4, 5, 6],
                "date": "", "start": "00:00", "end": "00:00", "volume": None, "shuffle": False}

        def broken(self, *a, **k):
            raise OSError("disk full")
        monkeypatch.setattr(Settings, "save", broken)
        win.apply_talio_config({"schedule": [item]}, "v4")
        assert [i["id"] for i in win.settings["schedule"]] == [7]            # still Talio's schedule, not the disk's
    finally:
        win.quitting = True
        win.control.close()
        win.close()


def test_secure_only_exact_localhost():
    assert talio.secure("http://127.0.0.1:8000/x") == "http://127.0.0.1:8000/x"
    assert talio.secure("http://localhost/x") == "http://localhost/x"
    assert talio.secure("http://localhost.example.com/x") == "https://localhost.example.com/x"
    assert talio.secure("http://127.0.0.1.nip.io/x") == "https://127.0.0.1.nip.io/x"
    assert talio.secure("example.com/x") == "https://example.com/x"


def test_parts_are_sent_after_approval(qapp, tmp_path):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        fake.answers += [{"pending": True}, {"pending": True}, {"commands": []}]
        for count in (1, 2, 3):
            win.talio.sync_now()
            assert wait(lambda: len(fake.received) == count and not win.talio.busy)
        approved = fake.received[2]["status"]
        assert "settings" in approved and "queue" in approved and "log" in approved
    finally:
        stop(win, fake)


def test_editing_the_key_after_refused_retries_at_once(qapp, tmp_path):
    from tplay.ui import SettingsDialog
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "WRONG", "talio_url": fake.url})
        win.talio.sync_now()
        assert wait(lambda: win.talio.error_kind == "refused")
        dialog = SettingsDialog(win.settings, win)
        dialog.talio_token.setText("DEV-1")
        dialog.accept()
        assert win.talio.error_kind == "" and win.talio.last_error == ""
        win.settings_changed()
        assert win.talio.timer.interval() == talio.POLL_SECONDS * 1000
        assert wait(lambda: win.talio.last_ok is not None)                # tried again at once
    finally:
        stop(win, fake)


def test_join_again_uses_the_typed_code(qapp, tmp_path):
    from tplay.ui import SettingsDialog
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update({"talio_on": True, "talio_token": "WRONG", "talio_url": fake.url})
        dialog = SettingsDialog(win.settings, win)
        dialog.talio_code.setText("abcd2345")
        dialog.talio_join_again_clicked()
        assert win.settings["talio_join_code"] == "ABCD-2345"
        assert win.settings["talio_token"].startswith("tp_")
        dialog.talio_refresh.stop()
    finally:
        stop(win, fake)


def test_a_failing_config_version_is_not_applied_every_sync(qapp, tmp_path, monkeypatch):
    fake = FakeTalio()
    win = make_window(tmp_path, "Lobby")
    try:
        calls = []
        def broken(*a, **k):
            calls.append(1)
            raise RuntimeError("bad")
        monkeypatch.setattr(win, "apply_talio_config", broken)
        fake.answer = {"config_version": "v1", "config": {"max_volume": 70}}
        win.settings.update({"talio_on": True, "talio_token": "DEV-1", "talio_url": fake.url})
        for count in (1, 2):
            win.talio.sync_now()
            assert wait(lambda: len(fake.received) == count and not win.talio.busy)
        assert len(calls) == 1
    finally:
        stop(win, fake)
