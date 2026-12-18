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
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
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
UDP_FLOOD_PER_SECOND = 200            # more rejected datagrams than this in a second: the input shows `fault: flooded` (nothing is dropped)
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

    def fail(self, ip, now, udp=False):
        if udp:
            return                   # a forged source address must never lock the real sender out
        with self.lock:
            recent = [t for t in self.failures.get(ip, []) if now - t < 60] + [now]
            self.failures[ip] = recent
            if len(recent) >= FAILS_PER_ADDRESS:
                self.locked[ip] = now + LOCK_S
                self.failures[ip] = []
            if len(self.failures) > 2000:
                for gone in [a for a, ts in self.failures.items() if not any(now - t < 60 for t in ts)]:
                    del self.failures[gone]

    def verify(self, ip, data, bearer="", udp=False):
        """(http status, text, input id, action). 200 only for a genuine, fresh, allowed trigger. A UDP datagram is
        never locked out by address (the address may be forged) and never capped: a signature check costs microseconds."""
        now = self.clock()
        with self.lock:
            if not udp and self.locked.get(ip, 0) > now:
                return 429, "Too many wrong signatures from this address: wait a minute.", "", ""
        if not isinstance(data, dict):
            return 400, "Send a JSON object.", "", ""
        input_id, action = data.get("input"), data.get("action")
        if not isinstance(input_id, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,16}", input_id) or action not in ACTIONS:
            return 400, "Send an input id and an action (%s)." % ", ".join(ACTIONS), "", ""
        entry = (self.keys() or {}).get(input_id)
        key = entry.get("key") if isinstance(entry, dict) else ""
        if not key:
            self.fail(ip, now, udp)                                      # an unknown input looks like a wrong signature
            return 401, "Not accepted.", "", ""
        if "sig" in data:
            ts, nonce, sig = data.get("ts"), data.get("nonce"), data.get("sig")
            if isinstance(ts, bool) or not isinstance(ts, int) or not isinstance(nonce, str) or \
                    not re.fullmatch(r"[0-9a-fA-F]{16,48}", nonce) or not isinstance(sig, str):
                self.fail(ip, now, udp)
                return 401, "Not accepted.", "", ""
            expected = trigger_signature(key, input_id, action, ts, nonce)
            if not hmac.compare_digest(sig.lower().encode(), expected.encode()):
                self.fail(ip, now, udp)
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
            # Plain mode: a fixed key in the Authorization header, for devices that cannot sign. Never "clear". Not over UDP.
            if udp or not entry.get("plain") or not bearer.startswith("Bearer ") or \
                    not hmac.compare_digest(bearer[7:].strip().encode(), key.encode()):
                self.fail(ip, now, udp)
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

    def __init__(self, host, port, gate, on_event, on_flood=None, clock=time.monotonic):
        self.gate, self.on_event, self.on_flood, self.clock = gate, on_event, on_flood, clock
        self.rejected = []                 # times of recent rejected datagrams
        self.flood_told = -1e9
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
            except OSError as error:
                if self.stopped or self.sock.fileno() == -1:
                    return
                # Windows raises instead of truncating: WSAEMSGSIZE (10040) for a datagram bigger than the buffer, and
                # WSAECONNRESET (10054) after an ICMP error. Neither may end the listener, or one oversized packet from
                # anyone on the network would switch the trigger off. The oversized one counts as rejected.
                if getattr(error, "winerror", None) == 10040:
                    self.handle(b"x" * (MAX_DATAGRAM + 1), "")
                    continue
                if isinstance(error, ConnectionResetError) or getattr(error, "winerror", None) in (10054, 10040):
                    continue
                return
            self.handle(data, address[0])

    def handle(self, data, ip):
        """One datagram. A good one is always checked and acted on; the rejected ones are only counted, to show a fault."""
        code, input_id, action = 400, "", ""
        if len(data) <= MAX_DATAGRAM:
            try:
                body = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                body = None
            if body is not None:
                code, _text, input_id, action = self.gate.verify(ip, body, "", udp=True)
        if code == 200:
            self.on_event(input_id, action, "udp")
            return
        now = self.clock()
        self.rejected = [t for t in self.rejected if now - t < 1.0] + [now]
        if len(self.rejected) > UDP_FLOOD_PER_SECOND and now - self.flood_told > 10 and self.on_flood is not None:
            self.flood_told = now
            self.on_flood()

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
        if not isinstance(device, str) or ".." in device or \
                not re.fullmatch(r"(COM\d{1,3}|/dev/[A-Za-z0-9_.\-]{1,40}|\\\\\.\\COM\d{1,3})", device):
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



# ---- relay contacts: the logic, and the readers of a serial port and a GPIO pin ----------------------------------------------------

UNSTABLE_CHANGES = 10                 # more changes than this in a minute: the line is unstable
UNSTABLE_QUIET_S = 30                 # and is ignored until it has been steady this long
RETRY_S = 5                           # a missing device is looked for again this often
POLL_S = 0.25


class ContactLogic:
    """What a contact line means, with a clock that is passed in (so a test can move it). The line must be in its active
    state for steady_ms before "start"; a release gives "clear" only when the input says so; a line that flips more than
    10 times in a minute is a fault and ignored until it has been steady for 30 s."""

    def __init__(self, steady_ms, on_release="nothing"):
        self.steady = steady_ms / 1000.0
        self.on_release = on_release
        self.level = None              # the last level read (True: the active state)
        self.since = 0.0               # when the level last changed
        self.fired = False
        self.changes = []
        self.unstable = False

    def update(self, level, now):
        """level: True when the contact is in its active state. Returns ["start"], ["clear"] or []."""
        events = []
        if self.level is None:
            self.level, self.since = level, now
        elif level != self.level:
            self.level, self.since = level, now
            self.changes = [t for t in self.changes if now - t < 60] + [now]
            if len(self.changes) > UNSTABLE_CHANGES:
                self.unstable = True
        if self.unstable:
            if now - self.since >= UNSTABLE_QUIET_S:
                self.unstable = False
                self.changes = []
            else:
                return events
        held = now - self.since >= self.steady
        if self.level and held and not self.fired:
            self.fired = True
            events.append("start")
        elif not self.level and held and self.fired:
            self.fired = False
            if self.on_release == "clear":
                events.append("clear")
        return events


class SerialReader:
    """A modem line of a serial port: DTR is raised so that a contact wired from DTR to CTS (DSR, DCD, RI) shows up as
    a line that is high while the contact is closed. Standard library only (termios and fcntl; ctypes on Windows)."""

    def __init__(self, device, line):
        self.device, self.line = device, line
        self.handle = None

    def open(self):
        if sys.platform == "win32":
            self._open_windows()
        else:
            self._open_posix()

    # POSIX
    def _open_posix(self):
        import stat
        if not os.path.exists(self.device):
            raise FileNotFoundError("device not found")
        try:
            fd = os.open(self.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except PermissionError:
            raise PermissionError("no permission to use %s (on Linux, add this user to the dialout group)" % self.device)
        except OSError as error:
            raise OSError("cannot open %s: %s" % (self.device, error.strerror or error))
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                raise OSError("%s is not a serial port" % self.device)
            import fcntl
            import termios
            fcntl.ioctl(fd, termios.TIOCMBIS, struct_int(termios.TIOCM_DTR))
        except Exception:
            os.close(fd)
            raise
        self.handle = fd

    def _bits(self):
        import termios
        return {"cts": termios.TIOCM_CTS, "dsr": termios.TIOCM_DSR, "dcd": termios.TIOCM_CD, "ri": termios.TIOCM_RI}[self.line]

    def read(self):
        if self.handle is None:
            raise FileNotFoundError("device not found")
        if sys.platform == "win32":
            return self._read_windows()
        import fcntl
        import termios
        try:
            raw = fcntl.ioctl(self.handle, termios.TIOCMGET, struct_int(0))
        except OSError:
            self.close()
            raise FileNotFoundError("device not found")        # unplugged while open
        return bool(struct_value(raw) & self._bits())

    # Windows (ctypes with declared argument types: a HANDLE is a pointer, not a 32-bit int)
    @staticmethod
    def _kernel():
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                       wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.EscapeCommFunction.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.EscapeCommFunction.restype = wintypes.BOOL
        kernel.GetCommModemStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetCommModemStatus.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        return kernel

    def _open_windows(self):
        import ctypes
        kernel = self._kernel()
        name = self.device if self.device.startswith("\\\\.\\") else "\\\\.\\" + self.device
        handle = kernel.CreateFileW(name, 0xC0000000, 0, None, 3, 0, None)       # GENERIC_READ|WRITE, OPEN_EXISTING
        invalid = ctypes.c_void_p(-1).value
        if handle is None or handle == invalid:
            code = ctypes.get_last_error()
            if code in (2, 3):
                raise FileNotFoundError("device not found")
            if code == 5:
                raise PermissionError("no permission to use %s (or another program has it open)" % self.device)
            raise OSError("cannot open %s (Windows error %d)" % (self.device, code))
        if not kernel.EscapeCommFunction(handle, 5):                              # SETDTR
            kernel.CloseHandle(handle)
            raise OSError("%s does not let T-Play raise DTR" % self.device)
        self.handle = handle

    def _read_windows(self):
        import ctypes
        from ctypes import wintypes
        status = wintypes.DWORD(0)
        if not self._kernel().GetCommModemStatus(self.handle, ctypes.byref(status)):
            self.close()
            raise FileNotFoundError("device not found")
        mask = {"cts": 0x10, "dsr": 0x20, "ri": 0x40, "dcd": 0x80}[self.line]     # MS_CTS_ON, DSR, RING, RLSD
        return bool(status.value & mask)

    def close(self):
        handle, self.handle = self.handle, None
        if handle is None:
            return
        try:
            if sys.platform == "win32":
                self._kernel().CloseHandle(handle)
            else:
                os.close(handle)
        except Exception:
            pass


def struct_int(value):
    import struct
    return struct.pack("I", value)


def struct_value(raw):
    import struct
    return struct.unpack("I", raw[:4])[0] if isinstance(raw, (bytes, bytearray)) else int(raw)


def run_tool(argv, timeout=3):
    """Run a command (a list: never a shell) and return (code, output, errors). Replaced in tests."""
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, shell=False)
    return done.returncode, done.stdout, done.stderr


GPIO_DEVICE = re.compile(r"[A-Za-z0-9_\-]{1,32}:\d{1,3}\Z")


class GpioReader:
    """A Raspberry Pi pin with a contact to ground, read with gpioget (libgpiod tools, version 1 or 2). The pin has the
    pull-up on, so a closed contact reads low. Never a shell: the chip and line are checked and passed as arguments."""

    def __init__(self, device, runner=None, which=shutil.which):
        if not GPIO_DEVICE.match(device or ""):
            raise ValueError("a GPIO device looks like gpiochip0:17")
        self.chip, self.pin = device.split(":")
        self.runner = runner or run_tool
        self.which = which
        self.version = 0

    def open(self):
        if not self.which("gpioget") and self.runner is run_tool:
            raise FileNotFoundError("install gpiod")
        try:
            code, out, err = self.runner(["gpioget", "--version"])
        except (FileNotFoundError, PermissionError):
            raise FileNotFoundError("install gpiod")
        text = (out or "") + (err or "")
        if code != 0 and "gpioget" not in text:
            raise FileNotFoundError("install gpiod")
        found = re.search(r"v?(\d+)\.\d+", text)
        self.version = 2 if found and int(found.group(1)) >= 2 else 1

    def command(self):
        if self.version == 2:
            return ["gpioget", "--bias=pull-up", "-c", self.chip, self.pin]
        return ["gpioget", "-B", "pull-up", self.chip, self.pin]

    @staticmethod
    def parse(text):
        """True when the line reads LOW (the contact is closed). Version 1 prints 0 or 1; version 2 prints "17"=active."""
        text = (text or "").strip()
        if re.search(r"=\s*inactive", text) or re.fullmatch(r"0", text):
            return True
        if re.search(r"=\s*active", text) or re.fullmatch(r"1", text):
            return False
        raise ValueError("gpioget said something unexpected")

    def read(self):
        if not self.version:
            self.open()
        try:
            code, out, err = self.runner(self.command())
        except (FileNotFoundError, PermissionError):
            raise FileNotFoundError("install gpiod")
        except subprocess.TimeoutExpired:
            raise OSError("gpioget did not answer")
        if code != 0:
            message = " ".join((err or "").split())[:80]
            if "No such file" in (err or "") or "cannot find" in (err or "").lower() or "not found" in (err or "").lower():
                raise FileNotFoundError("device not found")
            raise OSError("cannot read the pin: %s" % (message or "gpioget failed"))
        return self.parse(out)

    def close(self):
        pass


def make_reader(cfg):
    if cfg["type"] == "serial":
        return SerialReader(cfg["device"], cfg["line"])
    return GpioReader(cfg["device"])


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
        self.notify = None             # called with this state when it turns into a (new) fault

    def set_state(self, state, error=""):
        if state != self.state or error != self.error:
            self.state, self.error = state, error
            self.last_change = em.now_iso()
            if state == "fault" and self.notify is not None:
                self.notify(self)

    def as_dict(self):
        state = self.state if self.state != "fault" else "fault: %s" % self.error
        return {"id": self.cfg["id"], "name": self.cfg["name"], "type": self.cfg["type"], "state": state,
                "line": self.line, "last_signal": self.last_signal, "last_change": self.last_change,
                "error": self.error if self.state == "fault" else ""}


class InputManager(QtCore.QObject):
    """The inputs of one window: the network trigger (HTTP, UDP) and, for relay contacts, the readers."""

    changed = QtCore.Signal()
    flooded = QtCore.Signal()                          # from the UDP thread: many rejected datagrams in a second
    event_arrived = QtCore.Signal(str, str, str)       # input id, action, how (from the UDP thread to the window's thread)

    def __init__(self, controller, clock=time.time, reader_factory=None, poll=True):
        super().__init__(controller)
        self.controller = controller
        self.clock = clock
        self.reader_factory = reader_factory or make_reader
        self.states = {}
        self.contacts = {}                 # input id -> {"reader", "logic", "retry"}
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(int(POLL_S * 1000))
        self.timer.timeout.connect(self.tick)
        self.poll = poll
        self.udp = None
        self.gate = TriggerGate(self.keys, clock)
        self.event_arrived.connect(self.handle_action)
        self.flooded.connect(self.show_flood)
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
                state.created = self.clock()
            state.cfg = cfg
            state.notify = self.fault_seen
            if cfg["off"]:
                state.set_state("off")
            elif state.state == "off":
                state.set_state("ok")
            self.states[cfg["id"]] = state
        self.restart_udp()
        self.restart_contacts(configs)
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
                                   lambda input_id, action, how: self.event_arrived.emit(input_id, action, how),
                                   lambda: self.flooded.emit())
        except OSError as error:
            for state in self.states.values():
                if state.cfg["type"] == "udp":
                    state.set_state("fault", "the UDP port could not be opened: %s" % error)

    def show_flood(self):
        for state in self.states.values():
            if state.cfg["type"] == "udp" and not state.cfg["off"]:
                state.set_state("fault", "flooded")           # cleared by the next good datagram of that input
        self.changed.emit()

    def close(self):
        self.timer.stop()
        for contact in self.contacts.values():
            contact["reader"].close()
        self.contacts = {}
        if self.udp is not None:
            self.udp.close()
            self.udp = None

    def udp_port(self):
        return self.udp.port if self.udp is not None else 0

    # -- relay contacts (serial port, GPIO pin)
    def restart_contacts(self, configs=None):
        configs = self.configs() if configs is None else configs
        wanted = {c["id"]: c for c in configs if c["type"] in ("serial", "gpio") and not c["off"]}
        for ident in list(self.contacts):
            contact = self.contacts[ident]
            same = ident in wanted and contact["cfg"] == wanted[ident]
            if not same:
                contact["reader"].close()
                del self.contacts[ident]
        for ident, cfg in wanted.items():
            if ident in self.contacts:
                continue
            try:
                reader = self.reader_factory(cfg)
            except Exception as error:
                self.states[ident].set_state("fault", "%s" % error)
                continue
            self.contacts[ident] = {"cfg": cfg, "reader": reader, "logic": self.new_logic(cfg), "retry": 0.0, "open": False}
        if self.contacts or any(c["heartbeat_min"] for c in configs if c["type"] in TRIGGER_TYPES and not c["off"]):
            if self.poll:
                self.timer.start()
        else:
            self.timer.stop()

    def tick(self, now=None):
        """Every 250 ms: read each contact, and look for silent integrations. now is passed in by tests."""
        now = self.clock() if now is None else now
        for ident in list(self.contacts):
            self.contact_step(ident, now)
        self.supervise(now)

    def contact_step(self, ident, now):
        contact, state = self.contacts.get(ident), self.states.get(ident)
        if contact is None or state is None:
            return []
        if now < contact["retry"]:
            return []
        reader, cfg = contact["reader"], contact["cfg"]
        try:
            if not contact["open"]:
                reader.open()
                contact["open"] = True
            level = reader.read()
        except FileNotFoundError as error:
            return self.contact_failed(contact, state, now, str(error) or "device not found")
        except (OSError, ValueError) as error:
            return self.contact_failed(contact, state, now, str(error)[:120] or "cannot read the line")
        if cfg["type"] == "serial":
            active = level if cfg["active"] == "closed" else not level
        else:
            active = level if cfg["active"] == "closed" else not level            # GpioReader says True when closed
        state.line = "closed" if level else "open"
        logic = contact["logic"]
        events = logic.update(active, now)
        if logic.unstable:
            state.set_state("fault", "unstable")
        elif state.state == "fault":
            state.set_state("ok")                           # the device is back, or the line is steady again
        for event in events:
            if event == "start" and self.live_alert(ident):
                continue                                    # this input's alert is still active: one alert, not one per closing
            self.handle_action(ident, event, "contact")
        return events

    def contact_failed(self, contact, state, now, reason):
        contact["open"] = False
        contact["reader"].close()
        contact["retry"] = now + RETRY_S
        contact["logic"] = self.new_logic(contact["cfg"])     # starts again when it is back
        state.set_state("fault", reason)
        return []

    def new_logic(self, cfg):
        """A contact whose alert is still active (a restart, a power cut) starts as "already fired", so its release
        clears that alert (on_release: clear) and a closed contact does not raise a second one."""
        logic = ContactLogic(cfg["steady_ms"], cfg["on_release"])
        logic.fired = self.live_alert(cfg["id"])
        return logic

    def live_alert(self, input_id):
        ident = self.controller.raised_by.get(input_id)
        return bool(ident and self.controller.state.has(ident))

    def supervise(self, now):
        """A UDP or HTTP integration that said it would send a heartbeat and has gone quiet."""
        for ident, state in self.states.items():
            cfg = state.cfg
            if cfg["type"] not in TRIGGER_TYPES or cfg["off"] or not cfg["heartbeat_min"]:
                continue
            last = state.last_signal_ts or state.created
            late = now - last
            if late > cfg["heartbeat_min"] * 60:
                state.set_state("fault", "no signal for %d min" % max(cfg["heartbeat_min"], int(late // 60)))

    def fault_seen(self, state):
        """A new fault: the log (once per change), the status bar and every screen that shows the inputs."""
        text = "emergency input %s: %s" % (state.cfg["name"], state.error)
        from . import applog
        try:
            applog.write(text)
        except Exception:
            pass
        window = getattr(self.controller, "window", None)
        try:
            window.statusBar().showMessage("Emergency input fault: %s - %s" % (state.cfg["name"], state.error), 30000)
        except Exception:
            pass
        self.fault_text = text
        self.changed.emit()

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
                c.state.note_input(input_id, result["id"])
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
