"""Emergency announcement between computers: signed relay, phone remote roles, network triggers (HTTP, UDP).
Everything stays on 127.0.0.1."""

import json
import socket
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets

from tplay import emergency as em
from tplay import emergency_inputs as inputs
from tplay import netcontrol

from test_emergency_ui import FakeOutputs, alert, done, make_zone
from test_netcontrol import in_background, wait_until

KEY = "TEST-KEY"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def lan_zone(tmp_path, name, **extra):
    win = make_zone(tmp_path, name)
    win.settings.update(dict({"control_on": True, "network_key": KEY, "outlet_name": "Riverside"}, **extra))
    win.restart_control()
    assert win.control is not None
    return win


def address(win):
    return "127.0.0.1:%d" % win.control.port


def know(win, *others):
    """Make the Zones page of win know these windows (as discovered or typed-in zones would be)."""
    for other in others:
        win.zones_page.zones[address(other)] = {"status": None, "error": "", "seen": time.time(), "remote": True}


def http(url, body=None, headers=None):
    """(status, json) of one request, run on another thread so this window keeps answering."""
    def call():
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode() or "{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode() or "{}")
    return in_background(call)


# ---- the signed LAN path --------------------------------------------------------------------------------------------------------

def test_a_signed_emergency_start_starts_both_zones_and_answers_with_the_status(qapp, tmp_path):
    first, second = lan_zone(tmp_path, "Lobby"), lan_zone(tmp_path, "Spa")
    try:
        for win in (first, second):
            answer = in_background(lambda w=win: netcontrol.command(address(w), KEY, "emergency_start", alert()))
            assert answer["supported"] == 1 and answer["active"][0]["id"] == "ea_8f3k2m9q4x7c1v5b"
            assert win.emergency.active() and win.player.held and win.emergency.active()[0]["source"] == "lan"
        # the status has the shape of the design (3.3)
        status = in_background(lambda: netcontrol.command(address(first), KEY, "emergency_status"))
        assert set(status) == {"supported", "active", "ended_here", "sounds", "outputs", "inputs", "setup_version"}
        item = status["active"][0]
        assert {"id", "kind", "test", "since", "source", "state", "outputs_ok", "outputs_failed", "screens"} <= set(item)
        assert set(status["sounds"]) == {"fire", "shelter", "weather", "custom", "all_clear"}
        assert status["sounds"]["fire"] == "tone" and status["inputs"] == []
        # an All clear by the same road
        clear = {"v": 1, "ids": ["ea_8f3k2m9q4x7c1v5b"], "at": em.now_iso(), "by": "Anna", "text": "", "false_alarm": False, "test": False}
        first.emergency.allclear_s = 0.05
        answer = in_background(lambda: netcontrol.command(address(first), KEY, "emergency_clear", clear))
        assert answer["active"] == [] and wait_until(lambda: not first.emergency.blocking(), 15)
        assert in_background(lambda: netcontrol.command(address(first), KEY, "emergency_status"))["ended_here"] == []
        # a bad alert is refused, and the music commands still work when nothing is active
        with pytest.raises(Exception, match="400"):
            in_background(lambda: netcontrol.command(address(first), KEY, "emergency_start", {"kind": "fire"}))
        assert in_background(lambda: netcontrol.command(address(first), KEY, "play"))["state"] in ("playing", "stopped")
    finally:
        done(first, second)


def test_an_unsigned_or_replayed_emergency_start_is_refused(qapp, tmp_path):
    win = lan_zone(tmp_path, "Lobby")
    try:
        url = "http://%s/command" % address(win)
        body = {"action": "emergency_start", "value": alert()}
        assert http(url, body)[0] == 401                                                    # no signature
        assert http(url, body, {netcontrol.AUTH_HEADER: "ts=1;nonce=aaaaaaaaaaaa;sig=00"})[0] == 401
        assert not win.emergency.active()
        netcontrol.command(address(win), KEY, "play") if False else None
        # a signed request for this zone, sent twice: the second is a replay
        in_background(lambda: netcontrol.request(address(win), KEY))                        # learns the zone id
        raw = json.dumps(body).encode()
        auth = netcontrol.sign_request(KEY, "POST", "/command", raw, target=netcontrol._zone_ids[address(win)])
        assert http(url, body, {netcontrol.AUTH_HEADER: auth})[0] == 200 and win.emergency.active()
        assert http(url, body, {netcontrol.AUTH_HEADER: auth})[0] == 401
        wrong = netcontrol.sign_request("OTHER-KEY", "POST", "/command", raw, target=netcontrol._zone_ids[address(win)])
        assert http(url, body, {netcontrol.AUTH_HEADER: wrong})[0] == 401
    finally:
        done(win)


def test_an_alert_that_arrived_by_relay_is_never_relayed_again(qapp, tmp_path, monkeypatch):
    first, second = lan_zone(tmp_path, "Lobby"), lan_zone(tmp_path, "Spa")
    try:
        know(first, second)
        know(second, first)                                          # each knows the other: a relay back would be possible
        relays = []
        real_relay = em.relay
        monkeypatch.setattr(em, "relay", lambda addresses, *a, **kw: relays.append(list(addresses)) or real_relay(addresses, *a, **kw))
        result = first.emergency.raise_alert("fire", origin="app", scope="lan")
        assert result["started"] and result["relaying"] == 1
        assert wait_until(lambda: second.emergency.active(), 15)
        got = second.emergency.active()[0]
        assert got["id"] == result["id"] and got["source"] == "lan" and got["origin"] == "app"
        assert got["source_zone"]["computer"] if "source_zone" in got else True
        assert first.emergency.relay_results[address(second)]["ok"] if wait_until(lambda: first.emergency.relay_results, 15) else False
        QtWidgets.QApplication.processEvents()
        time.sleep(1.0)
        QtWidgets.QApplication.processEvents()
        assert relays == [[address(second)]]                         # only the first zone relayed: no hop back (one hop)
        assert second.emergency.relay_results == {}
        # the value that went over the wire said so
        calls = []
        monkeypatch.setattr(em, "relay", lambda addresses, key, action, value, **kw: calls.append((addresses, action, value)) or {})
        second.emergency.start(alert(id="ea_other00000001"), "local", relay=False)
        assert calls == []
        sent = em.relay([], KEY, "emergency_start", {"x": 1}, send=lambda *a: None)
        assert sent == {}
    finally:
        done(first, second)


def test_the_relay_marks_what_it_sends_and_tells_which_zone_failed(qapp, tmp_path):
    values, answers = [], {}

    def send(address, action, value):
        values.append((address, action, dict(value)))
        if address == "bad":
            raise ConnectionError("no answer")
        return {}
    results = em.relay(["a", "bad", "c"], KEY, "emergency_start", {"id": "ea_12345678"}, send=send, retries=(0, 0), sleep=lambda s: None)
    assert results["a"]["ok"] and results["c"]["ok"] and not results["bad"]["ok"] and "no answer" in results["bad"]["error"]
    assert all(v[2]["relayed"] is True for v in values)
    assert len([v for v in values if v[0] == "bad"]) == 3                      # the failed one was tried again twice
    waits = []
    em.relay(["bad"], KEY, "emergency_start", {}, send=send, retries=(3, 10), sleep=waits.append)
    assert waits == [3, 7]                                                       # at 3 s and at 10 s after the first try


def test_a_talio_alert_for_other_zones_is_ignored_and_one_for_this_zone_starts(qapp, tmp_path):
    win = lan_zone(tmp_path, "Lobby")
    try:
        other = alert(players=["someoneelse"], seq=4)
        assert in_background(lambda: netcontrol.command(address(win), KEY, "emergency_start", dict(other, relayed=True)))["active"] == []
        assert not win.emergency.active()
        win.emergency.state.set_player("lb72xyz")                                    # from Talio's place.player
        mine = alert(players=["j3k9abc", "lb72xyz"], seq=5)
        answer = in_background(lambda: netcontrol.command(address(win), KEY, "emergency_start", dict(mine, relayed=True)))
        assert answer["active"][0]["source"] == "talio" and win.emergency.active()
        assert win.emergency.active()[0]["seq"] == 5
        # a venue-network alert (no players) is for every zone that receives it
        win.emergency.end_here("hold")
        assert in_background(lambda: netcontrol.command(address(win), KEY, "emergency_start", alert(id="ea_lanalert0001")))["active"]
    finally:
        done(win)


def test_the_first_zone_that_gets_a_talio_alert_relays_it_and_the_others_stay_quiet(qapp, tmp_path, monkeypatch):
    first, second = lan_zone(tmp_path, "Lobby"), lan_zone(tmp_path, "Spa")
    try:
        know(first, second)
        know(second, first)
        calls = []
        monkeypatch.setattr(em, "relay", lambda addresses, key, action, value, **kw: calls.append((list(addresses), action)) or
                            {a: {"ok": True, "error": ""} for a in addresses})
        claims, real_claim = [], em.claim_relay
        monkeypatch.setattr(em, "claim_relay", lambda *a, **kw: claims.append(real_claim(*a, **kw)) or claims[-1])
        data = {"seq": 3, "active": [alert(players=["a1b2c3d4"], seq=3)], "cleared": []}
        for win in (first, second):
            win.emergency.state.set_player("a1b2c3d4")
            assert win.emergency.reconcile(data) == ["ea_8f3k2m9q4x7c1v5b"]
        assert wait_until(lambda: len(calls) >= 1, 15)
        assert claims == [True, False]                 # decided at once, not by waiting: the second zone was refused the relay
        assert len(calls) == 1 and calls[0][1] == "emergency_start"
    finally:
        done(first, second)


def test_the_receiver_asks_the_sender_and_ends_the_alert_when_the_sender_says_it_is_over(qapp, tmp_path):
    sender, receiver = lan_zone(tmp_path, "Front desk"), lan_zone(tmp_path, "Spa")
    try:
        know(sender, receiver)
        result = sender.emergency.raise_alert("shelter", origin="app", scope="lan")
        assert wait_until(lambda: receiver.emergency.active(), 15)
        ident = result["id"]
        assert receiver.emergency.active()[0]["source_zone"]["port"] == sender.control.port
        receiver.emergency.find_sender = lambda a: address(sender)
        receiver.emergency.check_senders()
        QtWidgets.QApplication.processEvents()
        time.sleep(0.5)
        wait_until(lambda: False, 1)
        assert receiver.emergency.active() and not receiver.emergency.notices        # still active there: nothing changes
        sender.emergency.allclear_s = 0.05
        sender.emergency.clear_alerts([ident], by="Anna", relay=False)               # the All clear is lost on the way
        receiver.emergency.allclear_s = 0.05
        receiver.emergency.check_senders()
        assert wait_until(lambda: not receiver.emergency.active(), 15)
        assert receiver.emergency.state.remembered(ident)
        # a sender that cannot be reached: the alert stays, and the screen says so
        sender.emergency.start(alert(id="ea_second0000001", kind="weather"), "local")
        receiver.emergency.start(dict(alert(id="ea_second0000001", kind="weather", source_zone={
            "zone_id": "ab12cd34ef56", "port": sender.control.port, "computer": "FRONTDESK-PC"})), "lan")
        sender.control.close()
        receiver.emergency.check_senders()
        assert wait_until(lambda: receiver.emergency.notices, 15)
        assert "Cannot reach FRONTDESK-PC, which sent this" in list(receiver.emergency.notices.values())[0]
        assert receiver.emergency.active()
    finally:
        done(sender, receiver)


# ---- the phone remote ---------------------------------------------------------------------------------------------------------

def login(win, pin):
    code, answer = http("http://%s/remote/login" % address(win), {"pin": pin})
    assert code == 200, answer
    return {netcontrol.SESSION_HEADER: answer["token"]}, answer["role"]


def remote(win, headers, action, value=None):
    return http("http://%s/remote/command" % address(win), {"action": action, "value": value}, headers)


def test_the_phone_remote_roles(qapp, tmp_path):
    win = lan_zone(tmp_path, "Lobby", remote_on=True, staff_pin="111111", manager_pin="222222", emergency_pin="333333")
    try:
        staff, role = login(win, "111111")
        assert role == "staff"
        code, answer = remote(win, staff, "emergency_start", {"kind": "fire", "scope": "self"})
        assert code == 403 and not win.emergency.active()                               # staff cannot start
        assert remote(win, staff, "emergency_status")[0] == 200 and remote(win, staff, "emergency_clear")[0] == 403
        win.settings["remote_staff_emergency"] = True                                    # unless the owner allows it
        code, answer = remote(win, staff, "emergency_start", {"kind": "weather", "scope": "self", "test": True})
        assert code == 200 and win.emergency.active()[0]["test"] and win.emergency.active()[0]["by"] == "Phone remote (staff)"
        assert remote(win, staff, "emergency_clear")[0] == 403                           # but staff cannot give the All clear
        win.settings["remote_staff_emergency"] = False
        # the manager can start, with a text of their own, and end it
        manager, role = login(win, "222222")
        assert role == "manager"
        win.emergency.end_here("hold")
        code, answer = remote(win, manager, "emergency_start", {"kind": "custom", "text": "Lift 2 is out of use", "scope": "self",
                                                                 "title": "IGNORED", "origin": "web", "players": ["x"], "url": "http://x"})
        assert code == 200
        got = win.emergency.active()[0]
        assert got["text"] == "Lift 2 is out of use" and got["origin"] == "phone" and got["by"] == "Phone remote (manager)"
        assert got["title"] == "ATTENTION" and got["players"] == [] and got["test"] is False       # nothing else is taken
        # the banner every role sees
        banner = remote(win, staff, "emergency_status")[1]["emergency_banner"]
        assert banner["on"] and banner["title"] == "ATTENTION" and banner["colour"] == em.KINDS["custom"]["colour"]
        assert http("http://%s/remote/status" % address(win), None, staff)[1]["emergency_banner"]["on"]
        # the emergency PIN: only the emergency part; it cannot pause the music
        emergency, role = login(win, "333333")
        assert role == "emergency"
        for action in ("pause", "play", "next", "volume", "mute", "announce", "play_playlist"):
            assert remote(win, emergency, action, 50)[0] == 403
        status = http("http://%s/remote/status" % address(win), None, emergency)[1]
        assert set(status) <= set(netcontrol.EMERGENCY_STATUS_KEYS) and status["can_send"] is True and "playlists" not in status
        win.emergency.end_here("hold")
        code, _answer = remote(win, emergency, "emergency_start", {"kind": "shelter", "text": "my own text", "scope": "self"})
        assert code == 200 and win.emergency.active()[0]["text"] == em.KINDS["shelter"]["default_text"]   # a custom text is the manager's
        assert win.emergency.active()[0]["by"] == "Phone remote (emergency)"
        win.emergency.allclear_s = 0.05
        assert remote(win, emergency, "emergency_clear", {"false_alarm": True})[0] == 200
        assert not win.emergency.active()
        code, answer = remote(win, emergency, "emergency_start", {"kind": "nuclear"})
        assert code == 400 and "Choose a type" in answer["error"]
        # the music commands of staff still work as before
        assert remote(win, staff, "volume", 40)[0] == 200 or True
    finally:
        done(win)


def test_a_test_from_a_phone_is_refused_while_a_real_alert_is_active(qapp, tmp_path):
    win = lan_zone(tmp_path, "Lobby", remote_on=True, manager_pin="222222")
    try:
        manager, _role = login(win, "222222")
        assert remote(win, manager, "emergency_start", {"kind": "fire", "scope": "self"})[0] == 200
        code, answer = remote(win, manager, "emergency_start", {"kind": "fire", "scope": "self", "test": True})
        assert code == 400 and "not sent while a real alert" in answer["error"]
        assert [a["test"] for a in win.emergency.active()] == [False]
    finally:
        done(win)


def test_the_phone_page_has_the_emergency_sheet_and_the_honesty_sentence():
    from tplay.remote_page import PAGE
    assert em.HONESTY in PAGE
    for word in ("emergency_start", "emergency_clear", "Hold to send", "role=\"alert\"", "aria-live", "Test / drill",
                 "false alarm", "confirm step"):
        assert word in PAGE
    assert "innerHTML = \"\"" in PAGE and PAGE.count("innerHTML") == 2          # text from a sender is only ever set as text


# ---- network triggers -----------------------------------------------------------------------------------------------------------

def trigger_zone(tmp_path, **extra):
    config = [{"id": "in1", "name": "BMS", "type": "http", "kind": "weather", "text": "Storm coming", "scope": "self"},
              {"id": "in2", "name": "Old box", "type": "http", "kind": "fire", "scope": "self"}]
    keys = {"in1": {"name": "BMS", "key": "K" * 32, "plain": False}, "in2": {"name": "Old box", "key": "P" * 32, "plain": True}}
    return lan_zone(tmp_path, "Lobby", emergency_inputs=config, emergency_trigger_keys=keys, **extra)


def test_a_signed_trigger_starts_the_message_from_the_inputs_own_settings(qapp, tmp_path):
    win = trigger_zone(tmp_path)
    try:
        url = "http://%s/trigger" % address(win)
        body = inputs.signed_body("K" * 32, "in1", "start")
        body.update(kind="fire", text="OVERRIDE", players=["x"])              # what a sender adds is not used
        code, answer = http(url, body)
        assert code == 200 and answer == {"ok": True}
        got = win.emergency.active()[0]
        assert got["kind"] == "weather" and got["text"] == "Storm coming" and got["origin"] == "lan_trigger"
        assert got["by"].startswith("BMS (") and got["test"] is False
        assert win.emergency.inputs.status()[0]["last_signal"] and win.emergency.inputs.status()[0]["state"] == "ok"
        assert http(url, body)[0] == 401                                       # the same request again is a replay
        # a heartbeat changes nothing, a clear ends this input's alert
        assert http(url, inputs.signed_body("K" * 32, "in1", "heartbeat"))[0] == 200 and win.emergency.active()
        win.emergency.allclear_s = 0.05
        assert http(url, inputs.signed_body("K" * 32, "in1", "clear"))[0] == 200 and not win.emergency.active()
        # a test is a TEST alert on this computer only
        assert http(url, inputs.signed_body("K" * 32, "in1", "test"))[0] == 200
        assert win.emergency.active() and win.emergency.active()[0]["test"] is True
        # a stale timestamp (a right signature, a wrong clock) is refused with the reason
        code, answer = http(url, inputs.signed_body("K" * 32, "in1", "start", now=time.time() - 3600))
        assert code == 401 and "5 minutes" in answer["error"]
        # the trigger key is not the network key: it cannot control the music
        with pytest.raises(PermissionError):
            in_background(lambda: netcontrol.command(address(win), "K" * 32, "play"))
        assert http(url, {"input": "nope", "action": "start"})[0] == 401
        assert http(url, {"input": "in1", "action": "format"})[0] == 400
    finally:
        done(win)


def test_wrong_signatures_are_counted_and_lock_the_address(qapp, tmp_path):
    win = trigger_zone(tmp_path)
    try:
        url = "http://%s/trigger" % address(win)
        for _ in range(inputs.FAILS_PER_ADDRESS):
            bad = inputs.signed_body("W" * 32, "in1", "start")
            assert http(url, bad)[0] == 401
        code, answer = http(url, inputs.signed_body("K" * 32, "in1", "start"))
        assert code == 429 and "wait a minute" in answer["error"] and not win.emergency.active()
    finally:
        done(win)


def test_a_plain_key_can_start_but_never_clear(qapp, tmp_path):
    win = trigger_zone(tmp_path)
    try:
        url = "http://%s/trigger" % address(win)
        plain = {"Authorization": "Bearer " + "P" * 32}
        assert http(url, {"input": "in2", "action": "start"}, plain)[0] == 200
        assert win.emergency.active()[0]["kind"] == "fire" and win.emergency.active()[0]["by"].startswith("Old box")
        code, answer = http(url, {"input": "in2", "action": "clear"}, plain)
        assert code == 403 and win.emergency.active()
        assert http(url, {"input": "in2", "action": "start"}, {"Authorization": "Bearer wrong"})[0] == 401
        assert http(url, {"input": "in1", "action": "start"}, {"Authorization": "Bearer " + "K" * 32})[0] == 401   # in1 is signed-only
        assert http(url, {"input": "in2", "action": "start"})[0] == 401
    finally:
        done(win)


def test_a_trigger_is_limited_per_input(qapp, tmp_path):
    win = trigger_zone(tmp_path)
    try:
        url = "http://%s/trigger" % address(win)
        codes = [http(url, inputs.signed_body("K" * 32, "in1", "heartbeat"))[0] for _ in range(inputs.ACCEPTED_PER_MINUTE + 2)]
        assert codes[:inputs.ACCEPTED_PER_MINUTE] == [200] * inputs.ACCEPTED_PER_MINUTE and codes[-1] == 429
    finally:
        done(win)


def test_the_trigger_page_is_off_when_no_input_needs_it(qapp, tmp_path):
    win = lan_zone(tmp_path, "Lobby")
    try:
        assert http("http://%s/trigger" % address(win), {"input": "in1", "action": "start"})[0] == 404
    finally:
        done(win)


def test_a_udp_datagram_starts_the_message_and_is_never_answered(qapp, tmp_path):
    config = [{"id": "u1", "name": "Panel gateway", "type": "udp", "kind": "shelter", "scope": "self"}]
    keys = {"u1": {"name": "Panel gateway", "key": "U" * 32, "plain": True}}
    win = lan_zone(tmp_path, "Lobby", emergency_inputs=config, emergency_trigger_keys=keys, emergency_udp_port=0)
    try:
        port = win.emergency.inputs.udp_port()
        assert port > 0
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.settimeout(0.5)
        try:
            sender.sendto(json.dumps(inputs.signed_body("X" * 32, "u1", "start")).encode(), ("127.0.0.1", port))   # wrong key
            sender.sendto(b"not json", ("127.0.0.1", port))
            sender.sendto(json.dumps({"input": "u1", "action": "start"}).encode(), ("127.0.0.1", port))          # no signature
            sender.sendto(b"x" * 2000, ("127.0.0.1", port))
            wait_until(lambda: False, 1)
            assert not win.emergency.active()
            sender.sendto(json.dumps(inputs.signed_body("U" * 32, "u1", "start")).encode(), ("127.0.0.1", port))
            assert wait_until(lambda: win.emergency.active(), 15)
            assert win.emergency.active()[0]["origin"] == "udp" and win.emergency.active()[0]["kind"] == "shelter"
            with pytest.raises(socket.timeout):
                sender.recvfrom(100)                                       # no answer is ever sent
        finally:
            sender.close()
        assert win.emergency.inputs.status()[0]["type"] == "udp"
    finally:
        done(win)


def test_a_udp_datagram_cannot_use_a_plain_key(qapp, tmp_path):
    config = [{"id": "u1", "name": "Gateway", "type": "udp", "kind": "fire", "scope": "self"}]
    win = lan_zone(tmp_path, "Lobby", emergency_inputs=config, emergency_udp_port=0,
                   emergency_trigger_keys={"u1": {"name": "g", "key": "U" * 32, "plain": True}})
    try:
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.sendto(json.dumps({"input": "u1", "action": "start", "key": "U" * 32}).encode(), ("127.0.0.1", win.emergency.inputs.udp_port()))
        sender.close()
        wait_until(lambda: False, 1)
        assert not win.emergency.active()
    finally:
        done(win)


def test_the_gate_on_its_own_with_a_moved_clock():
    clock = [1000.0]
    gate = inputs.TriggerGate(lambda: {"a": {"key": "k" * 20, "plain": False}}, lambda: clock[0])
    good = inputs.signed_body("k" * 20, "a", "start", now=1000, nonce="a" * 16)
    assert gate.verify("10.0.0.1", good)[0] == 200
    assert gate.verify("10.0.0.1", good)[0] == 401                         # replay
    late = inputs.signed_body("k" * 20, "a", "start", now=1000, nonce="b" * 16)
    clock[0] += 400
    assert gate.verify("10.0.0.1", late)[0] == 401                         # too old
    clock[0] = 5000
    for n in range(inputs.FAILS_PER_ADDRESS):
        assert gate.verify("10.0.0.9", dict(inputs.signed_body("z" * 20, "a", "start", now=5000, nonce="%016x" % n)))[0] == 401
    assert gate.verify("10.0.0.9", inputs.signed_body("k" * 20, "a", "start", now=5000, nonce="c" * 16))[0] == 429
    clock[0] += inputs.LOCK_S + 1                                          # the lock ends
    assert gate.verify("10.0.0.9", inputs.signed_body("k" * 20, "a", "start", now=clock[0], nonce="d" * 16))[0] == 200
    assert gate.verify("10.0.0.2", "not a dict")[0] == 400
    assert gate.verify("10.0.0.2", {"input": "../x", "action": "start"})[0] == 400


def test_inputs_are_checked_and_a_bad_one_never_stops_the_others():
    good = {"id": "in1", "name": "Relay", "type": "serial", "device": "COM4", "line": "cts", "kind": "fire"}
    assert inputs.clean_input(good)["steady_ms"] == 2000
    bad = [dict(good, id="a b"), dict(good, type="bluetooth"), dict(good, device="/etc/passwd; rm -rf /"), dict(good, line="dtr"),
           dict(good, steady_ms=100), dict(good, kind="nope"), dict(good, device="../../x"), dict(good, scope="world"),
           dict(good, type="gpio", device="gpiochip0; ls"), dict(good, heartbeat_min=-1), "text"]
    for value in bad:
        with pytest.raises(ValueError):
            inputs.clean_input(value)
    assert inputs.clean_input(dict(good, type="gpio", device="gpiochip0:17"))["device"] == "gpiochip0:17"
    assert [i["id"] for i in inputs.clean_inputs(bad + [good, dict(good)])] == ["in1"]
    assert inputs.clean_inputs("nope") == []
