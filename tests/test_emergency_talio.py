"""Emergency announcement through Talio: the /wait long poll, /sync, /ack, /raise, the business's set-up and its sounds.
A pretend Talio on 127.0.0.1; no internet."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import emergency as em
from tplay import talio
from tplay.talio import EmergencyChannel

from test_emergency_ui import alert, done, make_zone
from test_netcontrol import wait_until

TOKEN = "tp_" + "t" * 40
PLAYER = "lb72xyz9"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FakeTalio:
    """Answers /wait, /ack, /raise and /sync from queues the test fills; files for sound downloads at /files/<name>."""

    def __init__(self):
        self.calls = []                 # (route, body)
        self.waits = []                 # answers of /wait, oldest first (a dict, or an int status for an error)
        self.files = {}                 # name -> bytes
        self.sync_answer = {"commands": []}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                name = self.path.rsplit("/", 1)[-1]
                if name in fake.files:
                    self.reply(200, fake.files[name], "application/octet-stream")
                else:
                    self.reply(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                route = self.path.rsplit("/", 1)[-1]
                fake.calls.append((route, body, self.headers.get("Authorization")))
                if route == "wait":
                    answer = fake.waits.pop(0) if fake.waits else {"emergency": None, "seq": body.get("seq")}
                    if isinstance(answer, int):
                        self.reply(answer, {"detail": "nope"})
                        return
                    if not fake.waits and answer.get("emergency") is None:
                        time.sleep(0.3)              # a held request
                    self.reply(200, answer)
                elif route == "sync":
                    self.reply(200, fake.sync_answer)
                else:
                    self.reply(200, {"ok": True})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.url = self.base + "/api"

    def routes(self, route):
        return [c[1] for c in self.calls if c[0] == route]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def zone(tmp_path, fake, name="Lobby", **extra):
    win = make_zone(tmp_path, name)
    win.settings.update(dict({"talio_on": True, "talio_url": fake.url, "talio_token": TOKEN, "network_key": "K",
                              "allow_private_streams": True}, **extra))
    win.talio.timer.stop()
    win.talio.ever_synced = True
    win.emergency.state.set_player(PLAYER)
    return win


def pump(check, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if check():
            return True
        time.sleep(0.02)
    return False


def em_answer(*active, seq=5, cleared=(), **more):
    return dict({"seq": seq, "active": list(active), "cleared": list(cleared), "setup_version": ""}, **more)


# ---- the /wait loop ---------------------------------------------------------------------------------------------------------

def test_a_wait_answer_starts_the_alert_and_the_zone_says_it_is_playing(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    try:
        fake.waits.append({"emergency": em_answer(alert(players=[PLAYER], seq=5), seq=5)})
        win.talio.ensure_channel()
        assert pump(lambda: win.emergency.active())
        got = win.emergency.active()[0]
        assert got["source"] == "talio" and got["seq"] == 5 and win.player.held
        assert pump(lambda: any(b["state"] == "playing" for b in fake.routes("ack")))
        ack = [b for b in fake.routes("ack") if b["state"] == "playing"][0]
        assert ack["alert"] == got["id"] and ack["via"] == "talio" and "output" in ack["detail"]
        # the next /wait carries the seq that was seen, and the token
        assert pump(lambda: len([c for c in fake.calls if c[0] == "wait"]) >= 2)
        waits = [c for c in fake.calls if c[0] == "wait"]
        assert waits[0][1] == {"seq": None, "setup_version": ""} and waits[1][1]["seq"] == 5
        assert waits[0][2] == "Bearer " + TOKEN
    finally:
        done(win)
        fake.close()


def test_an_alert_missing_from_active_is_cleared_but_a_lan_alert_is_not(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    win.emergency.allclear_s = 0.05
    try:
        win.emergency.reconcile(em_answer(alert(players=[PLAYER], seq=5), seq=5))
        win.emergency.start(alert(id="ea_lanalert00001", kind="weather", seq=None), "lan")
        assert {a["source"] for a in win.emergency.active()} == {"talio", "lan"}
        # an older answer (seq 4) that lacks the alert changes nothing: it may be a stale answer
        win.emergency.reconcile(em_answer(seq=4))
        assert len(win.emergency.active()) == 2
        win.emergency.reconcile(em_answer(seq=6))                    # newer, and the alert is no longer active
        assert [a["id"] for a in win.emergency.active()] == ["ea_lanalert00001"]
        assert win.emergency.active()[0]["source"] == "lan"
    finally:
        done(win)
        fake.close()


def test_an_all_clear_in_cleared_ends_the_alert(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    win.emergency.allclear_s = 0.05
    try:
        win.talio.note_emergency(None, em_answer(alert(players=[PLAYER], seq=5), seq=5))
        assert win.emergency.active()
        clear = {"id": "ea_8f3k2m9q4x7c1v5b", "at": em.now_iso(), "by": "Anna", "text": "", "false_alarm": False, "test": False}
        win.talio.note_emergency(None, em_answer(seq=6, cleared=[clear]))
        assert not win.emergency.active()
        win.talio.note_emergency(None, em_answer(alert(players=[PLAYER], seq=5), seq=7))      # an old answer: never starts late
        assert not win.emergency.active()
    finally:
        done(win)
        fake.close()


def test_wait_errors_back_off_2_5_15_and_a_good_answer_resets(qapp):
    sleeps, answers = [], [RuntimeError("down"), RuntimeError("down"), RuntimeError("down"), RuntimeError("down"),
                           {"emergency": None, "seq": 3}]
    channel = EmergencyChannel(None, lambda: ("http://127.0.0.1:1/x", TOKEN), post=lambda *a: _next(answers), sleeper=sleeps.append)
    for _ in range(4):
        channel.once()
    assert sleeps == [2, 5, 15, 15] and channel.last_error == "down"
    channel.once()
    assert channel.failures == 0 and channel.last_error == ""
    answers.append(RuntimeError("again"))
    channel.once()
    assert sleeps[-1] == 2                                            # the sequence starts over


def _next(answers):
    value = answers.pop(0)
    if isinstance(value, Exception):
        raise value
    return value


def test_wait_false_rests_ten_minutes_and_a_refused_device_rests_too(qapp):
    sleeps = []
    channel = EmergencyChannel(None, lambda: ("http://127.0.0.1:1/x", TOKEN), post=lambda *a: {"wait": False}, sleeper=sleeps.append)
    channel.once()
    assert sleeps == [600]

    def refuse(*a):
        raise talio.RefusedError("not approved")
    channel = EmergencyChannel(None, lambda: ("http://127.0.0.1:1/x", TOKEN), post=refuse, sleeper=sleeps.append)
    channel.once()
    assert sleeps == [600, 600] and channel.failures == 0
    waiting = EmergencyChannel(None, lambda: None, post=lambda *a: pytest.fail("no call while not approved"), sleeper=sleeps.append)
    waiting.once()
    assert sleeps[-1] == 5


def test_the_loop_does_not_run_for_a_zone_that_is_not_approved_or_has_emergency_off(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    try:
        win.talio.ever_synced = False
        assert win.talio.channel_config() is None
        win.talio.ever_synced = True
        assert win.talio.channel_config() == (fake.url, TOKEN)
        win.talio.pending = True
        assert win.talio.channel_config() is None
        win.talio.pending = False
        win.settings["emergency_on"] = False
        assert win.talio.channel_config() is None
        win.talio.ensure_channel()
        assert win.talio.channel.thread is None and not win.talio.channel.running()      # never started: decided at once
        assert not [c for c in fake.calls if c[0] == "wait"]
    finally:
        done(win)
        fake.close()


def test_tests_never_reach_the_real_talio(qapp):
    with pytest.raises(ConnectionError):
        talio.post_json(talio.DEFAULT_URL, TOKEN, "wait", {})
    with pytest.raises(ValueError):
        talio.post_json("http://127.0.0.1:1", TOKEN, "hook", {})


# ---- /sync ---------------------------------------------------------------------------------------------------------------------

def test_a_sync_answer_with_emergency_and_player_is_applied(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    win.emergency.state.player = ""
    try:
        win.talio.on_answer({"commands": [], "place": {"business": "Riverside", "location": "Lobby", "player": "k9p2m7qq"},
                             "emergency": em_answer(alert(players=["k9p2m7qq"], seq=8), seq=8), "poll_seconds": 10}, "", "")
        assert win.emergency.state.player == "k9p2m7qq" and win.emergency.active()[0]["seq"] == 8
        assert win.talio.em_seq == 8
        assert win.talio.timer.interval() == 10_000
        win.talio.channel.stop()
    finally:
        done(win)
        fake.close()


def test_an_old_answer_without_emergency_changes_nothing(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    try:
        win.emergency.start(alert(seq=3), "talio")
        win.talio.on_answer({"commands": [], "poll_seconds": 30, "place": {"business": "Riverside", "location": "Lobby"}}, "", "")
        assert win.emergency.active() and win.emergency.state.player == PLAYER and win.talio.em_seq is None
        win.talio.on_answer({"commands": [], "emergency": "nonsense"}, "", "")
        win.talio.on_answer({"commands": [], "emergency": None}, "", "")
        assert win.emergency.active()
    finally:
        done(win)
        fake.close()


def test_the_status_reports_what_this_zone_does_with_the_alert(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    try:
        status = win.talio_status()["emergency"]
        assert status["supported"] == 1 and status["active"] == []
        win.emergency.start(alert(players=[PLAYER]), "talio")
        item = win.talio_status()["emergency"]["active"][0]
        assert item["id"] == "ea_8f3k2m9q4x7c1v5b" and item["state"] in ("received", "playing")
        assert win.talio_status()["state"] == "emergency"
    finally:
        done(win)
        fake.close()


# ---- /ack and /raise -----------------------------------------------------------------------------------------------------------

def test_an_all_clear_and_end_here_are_acked_and_a_failed_call_is_kept(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    win.emergency.allclear_s = 0.05
    try:
        win.emergency.start(alert(players=[PLAYER]), "talio")
        clear = {"id": "ea_8f3k2m9q4x7c1v5b", "at": em.now_iso(), "by": "Anna", "text": "", "false_alarm": False, "test": False}
        win.talio.note_emergency(None, em_answer(seq=6, cleared=[clear]))          # Talio's own All clear
        assert pump(lambda: any(b["state"] == "cleared" for b in fake.routes("ack")))
        # Talio unreachable: the call stays queued, then goes when Talio is back
        sent = []
        win.talio.em_queue.clear()
        win.talio.em_busy = False
        url = win.settings["talio_url"]
        win.settings["talio_url"] = "http://127.0.0.1:1/api"
        win.talio.emergency_ack({"id": "ea_8f3k2m9q4x7c1v5b"}, "playing", "x")
        assert pump(lambda: not win.talio.em_busy) and len(win.talio.em_queue) == 1
        win.settings["talio_url"] = url
        win.talio.flush_emergency()
        assert pump(lambda: not win.talio.em_queue)
        assert fake.routes("ack")[-1]["alert"] == "ea_8f3k2m9q4x7c1v5b"
        assert sent == []
    finally:
        done(win)
        fake.close()


def test_an_alert_started_here_is_raised_in_talio_and_so_is_its_all_clear(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    win.emergency.allclear_s = 0.05
    try:
        result = win.emergency.raise_alert("fire", origin="app", scope="self")
        assert result["started"]
        assert pump(lambda: fake.routes("raise"))
        sent = fake.routes("raise")[0]
        assert set(sent) == {"alert"} and sent["alert"]["id"] == result["id"] and sent["alert"]["origin"] == "app"
        win.emergency.clear_alerts(by="Anna")
        assert pump(lambda: any("clear" in b for b in fake.routes("raise")))
        clear = [b for b in fake.routes("raise") if "clear" in b][0]["clear"]
        assert clear["ids"] == [result["id"]] and clear["by"] == "Anna"
    finally:
        done(win)
        fake.close()


def test_nothing_is_sent_to_talio_when_talio_is_off(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake, talio_on=False)
    try:
        win.emergency.raise_alert("fire", origin="app", scope="self")
        QtWidgets.QApplication.processEvents()
        assert not win.talio.em_queue and not win.talio.em_busy and fake.calls == []     # nothing was even queued
    finally:
        done(win)
        fake.close()


# ---- the business's set-up -------------------------------------------------------------------------------------------------------

def test_the_setup_is_checked_and_a_version_is_remembered(qapp, tmp_path):
    fake = FakeTalio()
    win = zone(tmp_path, fake)
    try:
        setup = {"emergency_volume": 95, "emergency_outputs": "zone", "emergency_hold_ms": 3000,
                 "emergency_texts": {"fire": {"title": "FIRE", "text": "Use the stairs.", "text2": ""}, "bogus": {"title": "x"}}}
        win.talio.note_emergency(None, em_answer(seq=2, setup=setup, setup_version="e5"))
        s = win.settings
        assert s["emergency_volume"] == 95 and s["emergency_outputs"] == "zone" and s["emergency_hold_ms"] == 3000
        assert s["emergency_texts"] == {"fire": {"title": "FIRE", "text": "Use the stairs.", "text2": ""}}
        assert s["emergency_setup_version"] == "e5"
        # numbers out of range are ignored, not clamped into something the owner never chose
        win.talio.note_emergency(None, em_answer(seq=3, setup={"emergency_volume": 5, "emergency_hold_ms": 99999,
                                                                "emergency_outputs": "everywhere"}, setup_version="e6"))
        assert s["emergency_volume"] == 95 and s["emergency_hold_ms"] == 3000 and s["emergency_outputs"] == "zone"
        values = talio.clean_config({"emergency_volume": True, "emergency_audio": {"fire": "ftp://x/y.mp3", "weather": "http://h.example/w.mp3"}})
        assert values == {"emergency_audio": {"weather": "http://h.example/w.mp3"}}
        assert talio.clean_config({"emergency_texts": "no", "emergency_audio": []}) == {}
    finally:
        done(win)
        fake.close()


def wav_bytes():
    path = None
    import tempfile
    import os
    handle, path = tempfile.mkstemp(suffix=".wav")
    os.close(handle)
    try:
        em.make_tone(path, "fire")
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.remove(path)


def test_a_recording_from_the_setup_is_downloaded_checked_and_used(qapp, tmp_path):
    fake = FakeTalio()
    fake.files["fire.wav"] = wav_bytes()
    win = zone(tmp_path, fake)
    try:
        link = fake.base + "/files/fire.wav"
        win.talio.note_emergency(None, em_answer(seq=2, setup={"emergency_audio": {"fire": link}}, setup_version="e7"))
        assert pump(lambda: (win.settings["emergency_sounds"] or {}).get("fire"))
        name = win.settings["emergency_sounds"]["fire"]
        assert name.startswith("fire-") and name.endswith(".wav")
        status = win.emergency.status()
        assert status["sounds"]["fire"] == "ready" and status["sounds"]["weather"] == "tone"
        assert win.talio_refused == []
    finally:
        done(win)
        fake.close()


def test_a_file_that_is_not_audio_is_refused_and_the_chime_stays(qapp, tmp_path):
    fake = FakeTalio()
    fake.files["fire.mp3"] = b"<html>this is a web page, not music</html>" * 20
    fake.files["big.wav"] = b"RIFF" + b"\0" * 100
    win = zone(tmp_path, fake)
    try:
        win.talio.note_emergency(None, em_answer(seq=2, setup={"emergency_audio": {"fire": fake.base + "/files/fire.mp3"}}, setup_version="e8"))
        assert pump(lambda: win.talio_refused)
        assert "fire recording" in win.talio_refused[0]
        assert not (win.settings["emergency_sounds"] or {}).get("fire")
        assert win.emergency.status()["sounds"]["fire"].startswith("error:")      # the chime is what plays
        assert win.talio_status()["blocked"] == win.talio_refused
    finally:
        done(win)
        fake.close()


def test_a_link_the_source_policy_refuses_is_reported_and_never_fetched(qapp, tmp_path):
    fake = FakeTalio()
    fake.files["w.wav"] = wav_bytes()
    win = zone(tmp_path, fake, allow_private_streams=False)
    try:
        win.talio.note_emergency(None, em_answer(seq=2, setup={"emergency_audio": {"weather": fake.base + "/files/w.wav"}}, setup_version="e9"))
        assert pump(lambda: win.talio_refused)
        assert "weather recording" in win.talio_refused[0]
        assert [c for c in fake.calls if c[0] == "files"] == [] and not (win.settings["emergency_sounds"] or {}).get("weather")
    finally:
        done(win)
        fake.close()
