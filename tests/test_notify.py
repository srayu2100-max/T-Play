"""LINE and Telegram alerts and the daily status message, against pretend LINE and Telegram servers."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import notify

from test_netcontrol import make_window


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def chats(monkeypatch):
    got = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ok = (self.path == "/botGOOD/sendMessage" or
                  (self.path == "/v2/bot/message/push" and self.headers.get("Authorization") == "Bearer LGOOD"))
            got.append((self.path, body))
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(b"{}")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    monkeypatch.setattr(notify, "TELEGRAM_API", base)
    monkeypatch.setattr(notify, "LINE_API", base)
    yield got
    server.shutdown()
    server.server_close()


def values(**changes):
    data = {"telegram_on": True, "telegram_token": "GOOD", "telegram_chat": "-100123", "line_on": True,
            "line_token": "LGOOD", "line_to": "Cgroup", "email_on": False, "email_to": "", "smtp_host": "",
            "smtp_user": "", "smtp_from": ""}
    data.update(changes)
    return data


def test_sends_to_telegram_and_line(chats):
    assert notify.channels(values()) == ["Telegram", "LINE"]
    assert notify.send(values(), "Spa needs attention", "Spa is not connected.") == []
    telegram = [b for p, b in chats if p.startswith("/bot")][0]
    line = [b for p, b in chats if p.startswith("/v2")][0]
    assert telegram["chat_id"] == "-100123" and "Spa is not connected." in telegram["text"]
    assert line["to"] == "Cgroup" and line["messages"][0]["text"].startswith("Spa needs attention")


def test_bad_tokens_are_reported(chats):
    failed = dict(notify.send(values(telegram_token="BAD", line_token="LBAD"), "x", "y"))
    assert "token" in failed["Telegram"] and "token" in failed["LINE"]
    assert notify.channels(values(line_on=False, telegram_chat="")) == []
    with pytest.raises(ValueError):
        notify.telegram("", "1", "x")


def test_warnings_and_daily_status_reach_the_chats(qapp, tmp_path, chats):
    win = make_window(tmp_path, "Lobby")
    try:
        win.settings.update(values(daily_report_on=True, daily_report_time="09:00"))
        page = win.zones_page
        page.ALERT_AFTER = 0
        page.zones["10.0.0.9:47810"] = {"status": None, "error": "", "seen": 0, "remote": True}
        page.on_answer("10.0.0.9:47810", None, "timed out")
        end = time.time() + 8
        while len(chats) < 2 and time.time() < end:
            QtWidgets.QApplication.processEvents()
            time.sleep(0.02)
        assert len(chats) == 2 and "needs attention" in chats[0][1].get("text", "") + str(chats[1][1])
        before = len(chats)
        assert not page.check_daily_report(time.strptime("2026-12-07 08:59", "%Y-%m-%d %H:%M"))   # too early
        assert page.check_daily_report(time.strptime("2026-12-07 09:01", "%Y-%m-%d %H:%M"))
        assert not page.check_daily_report(time.strptime("2026-12-07 18:00", "%Y-%m-%d %H:%M"))   # once a day
        while len(chats) < before + 2 and time.time() < end + 8:
            QtWidgets.QApplication.processEvents()
            time.sleep(0.02)
        daily = chats[before][1]
        text = daily.get("text") or daily["messages"][0]["text"]
        assert "daily music status" in text and "Lobby:" in text and "NOT CONNECTED" in text
    finally:
        win.quitting = True
        win.control.close()
        win.close()
