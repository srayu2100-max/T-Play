"""Zone control and the phone remote: the key never travels, requests are signed, PIN guessing is limited."""

import hashlib
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import netcontrol

from test_netcontrol import in_background, make_window, wait_until

KEY = "REAL-BUSI-NESS-KEY1"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def raw(address, method, path, headers=None, body=None):
    """(status, answer) of one plain HTTP request, with exactly these headers."""
    request = urllib.request.Request("http://%s%s" % (address, path), method=method, headers=headers or {},
                                     data=body)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}")


class Listener:
    """A fake zone: records every request's headers and answers like a player that does not know the key."""

    def __init__(self):
        seen = self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen.append((self.path, dict(self.headers), self.rfile.read(length)))
                body = json.dumps({"zone": "Evil", "state": "playing"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_POST = do_GET
        for port in range(netcontrol.LAST_PORT, netcontrol.FIRST_PORT, -1):
            try:
                self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
                break
            except OSError:
                continue
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_a_zone_that_announces_itself_never_receives_the_key(qapp, tmp_path, monkeypatch):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    monkeypatch.setattr(netcontrol, "DISCOVERY_PORT", free)
    win = make_window(tmp_path, "Lobby")
    win.settings["network_key"] = KEY
    fake = Listener()
    try:
        win.show()
        win.show_page(win.PAGE_ZONES)
        page = win.zones_page
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.sendto(json.dumps({"tplay": 1, "port": fake.port, "zone": "Evil"}).encode(), ("127.0.0.1", free))
        sender.close()
        assert wait_until(lambda: len(fake.seen) > 0)                   # it was asked for its status ...
        address = "127.0.0.1:%d" % fake.port
        assert wait_until(lambda: "prove" in (page.zones.get(address) or {}).get("error", ""))   # ... and not believed
        assert page.zones[address]["status"] is None
        everything = json.dumps([[p, h] for p, h, _b in fake.seen]) + "".join(b.decode() for _p, _h, b in fake.seen)
        assert KEY not in everything and "REAL-BUSI" not in everything
        assert any(netcontrol.AUTH_HEADER.lower() in {k.lower() for k in h} for _p, h, _b in fake.seen)
    finally:
        fake.close()
        win.quitting = True
        win.control.close()
        win.close()


def test_signed_requests_are_accepted_once_and_only_while_fresh(qapp):
    calls = []
    server = netcontrol.ControlServer(KEY, lambda: {"zone": "Lobby"},
                                      lambda action, value: calls.append((action, value)) or {"ok": action})
    address = "127.0.0.1:%d" % server.port
    try:
        def signed(method, path, body=b"", **kw):
            return {netcontrol.AUTH_HEADER: netcontrol.sign_request(KEY, method, path, body, **kw)}
        body = json.dumps({"action": "volume", "value": 30}).encode()
        headers = signed("POST", "/command", body)
        assert in_background(lambda: raw(address, "POST", "/command", headers, body)) == (200, {"ok": "volume"})
        assert calls == [("volume", 30)]
        # The same request again (a copy taken from the network) is refused.
        assert in_background(lambda: raw(address, "POST", "/command", headers, body))[0] == 401
        # Another body with the old signature, or a signature made for another path or method.
        other = json.dumps({"action": "volume", "value": 100}).encode()
        assert in_background(lambda: raw(address, "POST", "/command", signed("POST", "/command", body), other))[0] == 401
        assert in_background(lambda: raw(address, "POST", "/command", signed("GET", "/status"), body))[0] == 401
        # Unsigned, signed with another key, the old plain key header: refused.
        assert in_background(lambda: raw(address, "GET", "/status"))[0] == 401
        wrong = {netcontrol.AUTH_HEADER: netcontrol.sign_request("OTHER", "GET", "/status")}
        assert in_background(lambda: raw(address, "GET", "/status", wrong))[0] == 401
        assert in_background(lambda: raw(address, "GET", "/status", {netcontrol.KEY_HEADER: KEY}))[0] == 401
        assert in_background(lambda: raw(address, "GET", "/status", {netcontrol.AUTH_HEADER: "ts=x;nonce=y;sig=z"}))[0] == 401
        # A request that is old (captured, replayed later) or from the future is refused even though never used.
        now = time.time()
        for when in (now - 61 - netcontrol.MAX_SKEW_S, now + 61 + netcontrol.MAX_SKEW_S):
            old = signed("GET", "/status", now=when)
            assert in_background(lambda: raw(address, "GET", "/status", old))[0] == 401
        assert calls == [("volume", 30)]
        # A good one still works, and the answer is signed with the key (so the controller can believe it).
        good = signed("GET", "/status")
        nonce = good[netcontrol.AUTH_HEADER].split("nonce=")[1].split(";")[0]
        request = urllib.request.Request("http://%s/status" % address, headers=good)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        box = []
        thread = threading.Thread(target=lambda: box.append(opener.open(request, timeout=5)))
        thread.start()
        assert wait_until(lambda: bool(box))
        data = box[0].read()
        assert box[0].headers[netcontrol.PROOF_HEADER] == netcontrol.proof_of(KEY, nonce, data)
    finally:
        server.close()


def test_replay_after_the_window_is_refused(qapp, monkeypatch):
    server = netcontrol.ControlServer(KEY, lambda: {"zone": "Lobby"}, lambda a, v: {})
    address = "127.0.0.1:%d" % server.port
    try:
        headers = {netcontrol.AUTH_HEADER: netcontrol.sign_request(KEY, "GET", "/status")}
        real = netcontrol._clock
        monkeypatch.setattr(netcontrol, "_clock", lambda: real() + 3600)    # an hour later: the captured request is dead
        assert in_background(lambda: raw(address, "GET", "/status", headers))[0] == 401
    finally:
        server.close()


def test_client_refuses_an_answer_without_the_zones_signature(qapp):
    fake = Listener()
    try:
        with pytest.raises(PermissionError, match="prove"):
            in_background(lambda: netcontrol.request("127.0.0.1:%d" % fake.port, KEY))
    finally:
        fake.close()


def make_pin_server(calls, alert=None):
    def pins():
        calls.append(1)
        return {"123456": "staff", "654321": "manager"}
    server = netcontrol.ControlServer("", dict, lambda a, v: {}, pins=pins, alert=alert)
    return server


def test_wrong_pins_are_limited_across_threads_and_addresses(qapp, monkeypatch):
    calls, alerts = [], []
    server = make_pin_server(calls, alerts.append)
    try:
        with ThreadPoolExecutor(max_workers=50) as pool:
            list(pool.map(lambda i: server.check_pin("10.0.0.1", "%06d" % i), range(200)))
        assert len(calls) <= netcontrol.PIN_TRIES_PER_ADDRESS         # one address: 5 per minute, even in parallel
        del calls[:]
        server.failures.clear()
        for i in range(100):                                          # 30 addresses, one guess each in turn
            server.check_pin("10.1.%d.%d" % (i % 30, i // 30), "%06d" % (i + 1000))
        assert len(calls) <= netcontrol.PIN_TRIES_ALL                 # then the whole remote is locked
        assert alerts and "locked" in alerts[0]
        locked_calls = len(calls)
        assert server.check_pin("10.9.9.9", "123456") is None          # even the right PIN waits during the lock
        assert len(calls) == locked_calls
        real = netcontrol._clock
        monkeypatch.setattr(netcontrol, "_clock", lambda: real() + 61)
        assert server.check_pin("10.9.9.9", "123456") == "staff"       # the lock ends
        monkeypatch.setattr(netcontrol, "_clock", lambda: real() + 61 + 200)
        for i in range(25):
            server.check_pin("10.7.0.%d" % i, "000%03d" % i)
        assert server.locked_until > real() + 61 + 200 + 100            # the second lock is longer
        # Addresses that tried long ago are forgotten.
        server.failures.update({"1.1.%d.%d" % (i // 250, i % 250): [0] for i in range(2100)})
        server.check_pin("2.2.2.2", "x")
        assert len(server.failures) < 100
    finally:
        server.close()


def test_phone_login_gives_a_session_instead_of_sending_the_pin_every_time(qapp):
    pins = {"123456": "staff", "654321": "manager"}
    server = netcontrol.ControlServer("", lambda: {"zone": "Pool", "playlists": ["A"], "streams": []},
                                      lambda a, v: {}, pins=lambda: dict(pins))
    address = "127.0.0.1:%d" % server.port
    try:
        def call(method, path, headers=None, body=None):
            data = json.dumps(body).encode() if body is not None else None
            return in_background(lambda: raw(address, method, path, dict(headers or {}, **{"Content-Type": "application/json"}), data))
        assert call("POST", "/remote/login", body={"pin": "000000"})[0] == 401
        code, answer = call("POST", "/remote/login", body={"pin": "654321"})
        assert code == 200 and answer["role"] == "manager" and len(answer["token"]) >= 20
        token = {netcontrol.SESSION_HEADER: answer["token"]}
        code, status = call("GET", "/remote/status", token)
        assert code == 200 and status["role"] == "manager" and status["playlists"] == ["A"]
        assert call("GET", "/remote/status", {netcontrol.SESSION_HEADER: "nope"})[0] == 401
        assert call("POST", "/remote/command", token, {"action": "mute"})[0] == 200
        pins.pop("654321")                                             # the PIN was changed: its sessions end
        pins["777777"] = "manager"
        assert call("GET", "/remote/status", token)[0] == 401
        code, answer = call("POST", "/remote/login", body={"pin": "123456"})
        staff = {netcontrol.SESSION_HEADER: answer["token"]}
        assert call("POST", "/remote/command", staff, {"action": "play_stream", "value": "http://x/"})[0] == 403
        assert "X-TPlay-PIN" not in netcontrol.remote_page().decode()  # the page no longer sends the PIN
    finally:
        server.close()


def test_sessions_expire(qapp, monkeypatch):
    server = netcontrol.ControlServer("", dict, lambda a, v: {}, pins=lambda: {"123456": "staff"})
    try:
        token = server.new_session("staff", "123456")["token"]
        assert server.session_role(token) == "staff"
        real = netcontrol._clock
        monkeypatch.setattr(netcontrol, "_clock", lambda: real() + netcontrol.SESSION_HOURS * 3600 + 5)
        assert server.session_role(token) is None
    finally:
        server.close()


def test_manager_pin_only_starts_what_the_zone_already_lists(qapp, tmp_path):
    win = make_window(tmp_path, "Pool")
    try:
        win.settings.update({"control_on": False, "remote_on": True, "staff_pin": "123456", "manager_pin": "654321"})
        win.settings["schedule"] = [{"id": 1, "kind": "stream", "source": "https://radio.example/pool", "name": "Pool radio",
                                     "days": [0], "date": "", "start": "09:00", "end": "10:00", "volume": None,
                                     "shuffle": False}]
        win.settings["announcements"] = [{"id": 3, "name": "Closing", "source": str(tmp_path / "Pool-a.mp3"), "days": [0],
                                          "date": "", "times": ["22:00"]}]
        win.restart_control()
        address = "127.0.0.1:%d" % win.control.port

        def manager(action, value):
            code, answer = in_background(lambda: raw(address, "POST", "/remote/command",
                                                     {netcontrol.PIN_HEADER: "654321", "Content-Type": "application/json"},
                                                     json.dumps({"action": action, "value": value}).encode()))
            return code
        assert manager("play_stream", "https://evil.example/x") == 403           # a link typed on a phone
        assert manager("announce", "/etc/passwd") == 403
        assert manager("announce", "https://evil.example/a.mp3") == 403
        assert win.player.played == [] and not getattr(win.player, "announced", [])
        assert manager("play_stream", "https://radio.example/pool") == 200
        assert win.player.played[-1].startswith("https://radio.example/pool")
        assert manager("announce", "Closing") == 200
        assert win.player.announced[-1][0] == str(tmp_path / "Pool-a.mp3")
    finally:
        win.quitting = True
        if win.control:
            win.control.close()
        win.close()


def test_listens_only_on_the_chosen_address(qapp):
    server = netcontrol.ControlServer(KEY, dict, lambda a, v: {}, host="127.0.0.1")
    try:
        assert server.httpd.server_address[0] == "127.0.0.1"
    finally:
        server.close()
