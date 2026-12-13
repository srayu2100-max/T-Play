"""Inputs that can start an emergency message on a T-Play computer: a signed network trigger (HTTP and UDP), and, in
the second half of this file, a volt-free relay contact on a serial port or a Raspberry Pi GPIO pin.

An input carries only an ACTION (start, clear, test, heartbeat). What the message says, its kind, and whom it
reaches come from the input's configuration on this computer (docs/design/emergency-announcement.md, D9): a stolen
plain key can at worst raise an alarm, never silence one.

T-Play must never be wired into a fire panel's detection or sounder circuit. See docs/EMERGENCY.md.
"""

import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time

from PySide6 import QtCore

from . import emergency as em

ACTIONS = ("start", "clear", "test", "heartbeat")
TYPES = ("serial", "gpio", "udp", "http")
TRIGGER_TYPES = ("udp", "http")
LINES = ("cts", "dsr", "dcd", "ri")
MAX_SKEW_S = 300                      # the same window as zone control
FAILS_PER_ADDRESS = 5                 # wrong signatures per minute from one address: then it is locked for a minute
LOCK_S = 60
ACCEPTED_PER_MINUTE = 10              # accepted actions per input per minute
MAX_DATAGRAM = 1024
ORIGIN_OF = {"udp": "udp", "http": "lan_trigger", "serial": "contact", "gpio": "contact"}


def trigger_signature(key, input_id, action, ts, nonce):
    """HMAC-SHA256(trigger key, "TPlayTrigger1\\n<input>\\n<action>\\n<ts>\\n<nonce>") as hex."""
    text = "TPlayTrigger1\n%s\n%s\n%s\n%s" % (input_id, action, ts, nonce)
    return hmac.new(key.encode("utf-8"), text.encode("utf-8"), hashlib.sha256).hexdigest()


def signed_body(key, input_id, action, now=None, nonce=None):
    """The JSON body (as a dict) a sender posts to /trigger or sends as one UDP datagram."""
    ts = int(now if now is not None else time.time())
    nonce = nonce or secrets.token_hex(12)
    return {"v": 1, "input": input_id, "action": action, "ts": ts, "nonce": nonce,
            "sig": trigger_signature(key, input_id, action, ts, nonce)}


def new_trigger_key():
    """A random trigger key (32 bytes, shown once)."""
    return secrets.token_urlsafe(32)


class TriggerGate:
    """Decides whether a network trigger is genuine, for HTTP and UDP alike. keys() returns {input id: {"name", "key",
    "plain"}}. Pure Python and thread-safe: no window is touched here."""

    def __init__(self, keys, clock=time.time):
        self.keys = keys
        self.clock = clock
        self.lock = threading.Lock()
        self.seen = {}               # nonce -> time
        self.failures = {}           # address -> [times of wrong signatures]
        self.locked = {}             # address -> end of its lock
        self.accepted = {}           # input id -> [times]

    def fail(self, ip, now):
        with self.lock:
            recent = [t for t in self.failures.get(ip, []) if now - t < 60] + [now]
            self.failures[ip] = recent
            if len(recent) >= FAILS_PER_ADDRESS:
                self.locked[ip] = now + LOCK_S
                self.failures[ip] = []
            if len(self.failures) > 2000:
                for gone in [a for a, ts in self.failures.items() if not any(now - t < 60 for t in ts)]:
                    del self.failures[gone]

    def verify(self, ip, data, bearer=""):
        """(http status, text, input id, action). 200 only for a genuine, fresh, allowed trigger."""
        now = self.clock()
        with self.lock:
            if self.locked.get(ip, 0) > now:
                return 429, "Too many wrong signatures from this address: wait a minute.", "", ""
        if not isinstance(data, dict):
            return 400, "Send a JSON object.", "", ""
        input_id, action = data.get("input"), data.get("action")
        if not isinstance(input_id, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,16}", input_id) or action not in ACTIONS:
            return 400, "Send an input id and an action (%s)." % ", ".join(ACTIONS), "", ""
        entry = (self.keys() or {}).get(input_id)
        key = entry.get("key") if isinstance(entry, dict) else ""
        if not key:
            self.fail(ip, now)                                      # an unknown input looks like a wrong signature
            return 401, "Not accepted.", "", ""
        if "sig" in data:
            ts, nonce, sig = data.get("ts"), data.get("nonce"), data.get("sig")
            if isinstance(ts, bool) or not isinstance(ts, int) or not isinstance(nonce, str) or \
                    not re.fullmatch(r"[0-9a-fA-F]{16,48}", nonce) or not isinstance(sig, str):
                self.fail(ip, now)
                return 401, "Not accepted.", "", ""
            expected = trigger_signature(key, input_id, action, ts, nonce)
            if not hmac.compare_digest(sig.lower().encode(), expected.encode()):
                self.fail(ip, now)
                return 401, "Not accepted.", "", ""
            if abs(now - ts) > MAX_SKEW_S:                          # a right signature, but old or from a wrong clock
                return 401, "The time is more than 5 minutes from this computer's clock.", "", ""
            with self.lock:
                for old in [n for n, t in self.seen.items() if now - t > MAX_SKEW_S * 2]:
                    del self.seen[old]
                if (input_id, nonce) in self.seen or len(self.seen) > 20000:
                    return 401, "This request was already used.", "", ""
                self.seen[(input_id, nonce)] = now
        else:
            # Plain mode: a fixed key in the Authorization header, for devices that cannot sign. Never "clear".
            if not entry.get("plain") or not bearer.startswith("Bearer ") or \
                    not hmac.compare_digest(bearer[7:].strip().encode(), key.encode()):
                self.fail(ip, now)
                return 401, "Not accepted.", "", ""
            if action == "clear":
                return 403, "A plain key can start an alert but never end one.", "", ""
        with self.lock:
            recent = [t for t in self.accepted.get(input_id, []) if now - t < 60]
            if len(recent) >= ACCEPTED_PER_MINUTE:
                self.accepted[input_id] = recent
                return 429, "Too many actions for this input in a minute.", "", ""
            self.accepted[input_id] = recent + [now]
        return 200, "ok", input_id, action


class UdpListener:
    """Listens for signed trigger datagrams (one JSON object, at most 1 KB). Never answers, so the port cannot be
    used to bounce traffic at someone else. port 0 picks a free port (tests)."""

    def __init__(self, host, port, gate, on_event):
        self.gate, self.on_event = gate, on_event
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.5)
        self.sock.bind((host or "0.0.0.0", port))
        self.port = self.sock.getsockname()[1]
        self.stopped = False
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stopped:
            try:
                data, address = self.sock.recvfrom(MAX_DATAGRAM + 1)
            except socket.timeout:
                continue
            except OSError:
                return
            if len(data) > MAX_DATAGRAM:
                continue
            try:
                body = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            code, _text, input_id, action = self.gate.verify(address[0], body, "")
            if code == 200:
                self.on_event(input_id, action, "udp")

    def close(self):
        self.stopped = True
        try:
            self.sock.close()
        except OSError:
            pass


# ---- the configuration of one input ---------------------------------------------------------------------------------------------

def clean_input(value):
    """One input from the settings, checked, or ValueError."""
    if not isinstance(value, dict):
        raise ValueError("an input must be an object")
    input_id = value.get("id")
    if not isinstance(input_id, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,16}", input_id):
        raise ValueError("bad input id")
    kind = value.get("type")
    if kind not in TYPES:
        raise ValueError("unknown type of input")
    out = {"id": input_id, "name": em.clean_text(value.get("name", "") or input_id, 60, "name"), "type": kind,
           "device": "", "line": "cts", "active": "closed", "steady_ms": 2000, "kind": value.get("kind", "fire"),
           "text": em.clean_text(value.get("text", "") or "", 280, "text"), "test": bool(value.get("test", False)),
           "scope": value.get("scope", "lan"), "on_release": value.get("on_release", "nothing"), "heartbeat_min": 0,
           "off": bool(value.get("off", False))}
    if out["kind"] not in em.KINDS:
        raise ValueError("unknown kind of message")
    if out["scope"] not in ("lan", "self") or out["on_release"] not in ("nothing", "clear") or \
            value.get("active", "closed") not in ("closed", "open"):
        raise ValueError("bad scope, release or active setting")
    out["active"] = value.get("active", "closed")
    steady = value.get("steady_ms", 2000)
    if isinstance(steady, bool) or not isinstance(steady, int) or not 500 <= steady <= 10000:
        raise ValueError("steady_ms must be 500 to 10000")
    out["steady_ms"] = steady
    beat = value.get("heartbeat_min", 0)
    if isinstance(beat, bool) or not isinstance(beat, int) or not 0 <= beat <= 1440:
        raise ValueError("heartbeat_min must be 0 to 1440")
    out["heartbeat_min"] = beat
    device = value.get("device", "") or ""
    if kind == "serial":
        if not isinstance(device, str) or not re.fullmatch(r"(COM\d{1,3}|/dev/[A-Za-z0-9_.\-]{1,40}|\\\\\.\\COM\d{1,3})", device):
            raise ValueError("a serial device looks like COM4 or /dev/ttyUSB0")
        out["device"] = device
        if value.get("line", "cts") not in LINES:
            raise ValueError("the line is cts, dsr, dcd or ri")
        out["line"] = value.get("line", "cts")
    elif kind == "gpio":
        if not isinstance(device, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,32}:\d{1,3}", device):
            raise ValueError("a GPIO device looks like gpiochip0:17")
        out["device"] = device
    return out


def clean_inputs(values):
    """The inputs of the settings that are valid (a bad one is left out, never stops the others)."""
    good, seen = [], set()
    for value in values if isinstance(values, list) else []:
        try:
            item = clean_input(value)
        except ValueError:
            continue
        if item["id"] not in seen:
            seen.add(item["id"])
            good.append(item)
    return good


# ---- the inputs of one window ------------------------------------------------------------------------------------------------

class InputState:
    """What the window and Talio show about one input."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.state = "off" if cfg.get("off") else "ok"            # "ok", "off" or "fault" (then error says why)
        self.error = ""
        self.line = ""
        self.last_signal = ""
        self.last_change = em.now_iso()
        self.last_signal_ts = 0.0
        self.created = time.time()

    def set_state(self, state, error=""):
        if state != self.state or error != self.error:
            self.state, self.error = state, error
            self.last_change = em.now_iso()

    def as_dict(self):
        state = self.state if self.state != "fault" else "fault: %s" % self.error
        return {"id": self.cfg["id"], "name": self.cfg["name"], "type": self.cfg["type"], "state": state,
                "line": self.line, "last_signal": self.last_signal, "last_change": self.last_change,
                "error": self.error if self.state == "fault" else ""}


class InputManager(QtCore.QObject):
    """The inputs of one window: the network trigger (HTTP, UDP) and, for relay contacts, the readers."""

    changed = QtCore.Signal()
    event_arrived = QtCore.Signal(str, str, str)       # input id, action, how (from the UDP thread to the window's thread)

    def __init__(self, controller, clock=time.time):
        super().__init__(controller)
        self.controller = controller
        self.clock = clock
        self.states = {}
        self.udp = None
        self.gate = TriggerGate(self.keys, clock)
        self.event_arrived.connect(self.handle_action)
        self.fault_text = ""

    # -- what is configured
    def settings(self):
        return self.controller.settings

    def configs(self):
        return clean_inputs(self.settings()["emergency_inputs"])

    def keys(self):
        keys = self.settings()["emergency_trigger_keys"]
        return {k: v for k, v in keys.items() if isinstance(v, dict) and isinstance(v.get("key"), str)} \
            if isinstance(keys, dict) else {}

    def has_http(self):
        return any(c["type"] == "http" and not c["off"] for c in self.configs())

    def cfg(self, input_id):
        return next((c for c in self.configs() if c["id"] == input_id), None)

    # -- start and stop
    def restart(self):
        """Follow the settings: the UDP listener, and the state of each input."""
        configs = self.configs()
        old = self.states
        self.states = {}
        for cfg in configs:
            state = old.get(cfg["id"])
            if state is None or state.cfg["type"] != cfg["type"]:
                state = InputState(cfg)
            state.cfg = cfg
            if cfg["off"]:
                state.set_state("off")
            elif state.state == "off":
                state.set_state("ok")
            self.states[cfg["id"]] = state
        self.restart_udp()
        self.changed.emit()

    def restart_udp(self):
        wanted = any(c["type"] == "udp" and not c["off"] for c in self.configs())
        if self.udp is not None:
            self.udp.close()
            self.udp = None
        if not wanted:
            return
        try:
            self.udp = UdpListener(self.settings()["control_bind"].strip(), int(self.settings()["emergency_udp_port"]), self.gate,
                                   lambda input_id, action, how: self.event_arrived.emit(input_id, action, how))
        except OSError as error:
            for state in self.states.values():
                if state.cfg["type"] == "udp":
                    state.set_state("fault", "the UDP port could not be opened: %s" % error)

    def close(self):
        if self.udp is not None:
            self.udp.close()
            self.udp = None

    def udp_port(self):
        return self.udp.port if self.udp is not None else 0

    # -- what arrives
    def trigger_verify(self, ip, data, bearer):
        """Called on the zone-control server's thread for POST /trigger: (http status, answer dict, input id, action)."""
        code, text, input_id, action = self.gate.verify(ip, data, bearer)
        if code == 200:
            cfg = self.cfg(input_id)
            if cfg is None or cfg["type"] != "http" or cfg["off"]:
                return 404, {"error": "No such input."}, "", ""
            return 200, {"ok": True}, input_id, action
        return code, {"error": text}, "", ""

    def handle_action(self, input_id, action, how="http"):
        """An accepted action for an input (on the window's thread). Returns the id of the alert started, or ""."""
        cfg = self.cfg(input_id)
        state = self.states.get(input_id)
        if cfg is None or state is None or cfg["off"] or action not in ACTIONS:
            return ""
        if how in ("udp", "http") and cfg["type"] != how:
            return ""                                    # a UDP datagram cannot act for an HTTP input, and the other way round
        state.last_signal = em.now_iso()
        state.last_signal_ts = self.clock()
        if state.state != "ok" and cfg["type"] in TRIGGER_TYPES:
            state.set_state("ok")                        # a signal after a silence: the integration is back
        self.changed.emit()
        c = self.controller
        by = "%s (%s)" % (cfg["name"], self.computer())
        try:
            if action == "heartbeat":
                return ""
            if action == "clear":
                ident = c.raised_by.get(input_id)
                if ident and c.state.has(ident):
                    c.clear_alerts([ident], by=by[:80], text="")
                return ""
            test = cfg["test"] or action == "test"
            scope = "self" if action == "test" else cfg["scope"]
            result = c.raise_alert(cfg["kind"], text=cfg["text"], test=test, origin=ORIGIN_OF[cfg["type"]], by=by[:80], scope=scope)
            if result.get("started"):
                c.raised_by[input_id] = result["id"]
            return result["id"] if result.get("started") else ""
        except (ValueError, PermissionError) as error:
            state.set_state("fault", str(error))
            return ""

    @staticmethod
    def computer():
        from .emergency_ui import computer_name
        return computer_name()

    def test(self, input_id):
        """Settings > "Test input": a TEST alert on this computer only."""
        return self.handle_action(input_id, "test", "test")

    def status(self):
        """status.emergency.inputs (3.3)."""
        return [state.as_dict() for state in self.states.values()]
