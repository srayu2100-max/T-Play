"""Zone control over the network.

Player side: when "zone control" is on, each T-Play window runs a small web service (ports 47810-47909)
that answers status questions and play / pause / volume / change-music commands, but only when the request
carries the business's network key. It also announces itself on the local network every few seconds
(UDP broadcast to port 47800), so controllers find it without typing addresses.

Controller side: the Zone controller page listens for those announcements, adds outlets typed in by address
(for other buildings, reachable over a VPN), asks every player for its status every few seconds, and sends
commands.

The connection is plain HTTP inside your own network; use a VPN between buildings. The network key itself is never
sent: each request carries a signature (HMAC-SHA256 over the method, path, body, time and a one-time number made
with the key), the player refuses a signature it has seen or that is older than MAX_SKEW_S seconds, and its answer
carries a signature of its own, so a controller also knows the player really holds the key (a computer that only
announced itself on the network cannot answer correctly). The phone remote exchanges the PIN once for a session
token (valid SESSION_HOURS), and wrong PINs are limited per address and for all addresses together.
"""

import hashlib
import hmac
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
import sys
from urllib.parse import urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6 import QtCore

from . import __version__

DISCOVERY_PORT = 47800
FIRST_PORT, LAST_PORT = 47810, 47909
KEY_HEADER = "X-TPlay-Key"          # before 0.5.5 the key itself went here; a player no longer accepts it
AUTH_HEADER = "X-TPlay-Auth"        # "ts=<unix seconds>;nonce=<hex>;sig=<hex>"
PROOF_HEADER = "X-TPlay-Proof"      # the player's signature of its answer
SESSION_HEADER = "X-TPlay-Session"
ANNOUNCE_EVERY_MS = 5000
MAX_SKEW_S = 300                    # a signed request older (or newer) than this is refused (a player tells a controller
                                    # its own time, and the controller then signs with it; nonces stop replays)
SESSION_HOURS = 12
PIN_TRIES_PER_ADDRESS = 5           # wrong PINs per minute from one address
PIN_TRIES_ALL = 20                  # wrong PINs per minute from all addresses together; past it each try waits its turn
PIN_SLOWDOWN_S = 1.0                # (one try a second for everybody: slows a guesser, locks nobody out)
MAX_SESSIONS = 200
_clock = time.time                  # tests move it
_local_clock = time.time           # this computer's own clock, as the controller side reads it
_sleep = time.sleep


def _digest(key, *parts):
    return hmac.new(key.encode("utf-8"), b"\n".join(p if isinstance(p, bytes) else str(p).encode("utf-8")
                                                    for p in parts), hashlib.sha256).hexdigest()


def sign_request(key, method, path, body=b"", now=None, nonce=None, target=""):
    """The value of the X-TPlay-Auth header for one request (the key itself never leaves this computer).
    target is the address the request is for ("10.0.0.5:47810", as in its Host header): a signed request copied to
    another zone is refused there."""
    ts, nonce = str(int(now if now is not None else _clock())), nonce or secrets.token_hex(12)
    sig = _digest(key, "TPlay2", method.upper(), path, target, ts, nonce, hashlib.sha256(body).hexdigest())
    return "ts=%s;nonce=%s;sig=%s" % (ts, nonce, sig)


def proof_of(key, nonce, body):
    return _digest(key, "TPlay1-answer", nonce, hashlib.sha256(body).hexdigest())


def _parse_auth(text):
    fields = dict(part.split("=", 1) for part in (text or "").split(";") if "=" in part)
    if not all(k in fields for k in ("ts", "nonce", "sig")) or not (fields["ts"].isascii() and fields["ts"].isdigit() and len(fields["ts"]) <= 12) or \
            not (8 <= len(fields["nonce"]) <= 64):
        return None
    return fields


def new_key():
    """A random network key that is easy to read out and type: four groups of four letters and digits."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


class Bridge(QtCore.QObject):
    """Runs a function on the window's own thread and hands back the result (Qt widgets live there)."""

    call = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run, QtCore.Qt.QueuedConnection)

    def _run(self, job):
        func, box, done = job
        try:
            box.append((True, func()))
        except Exception as error:     # report it to the waiting request
            box.append((False, error))
        done.set()

    def run(self, func, timeout=5.0):
        box, done = [], threading.Event()
        self.call.emit((func, box, done))
        if not done.wait(timeout):
            raise TimeoutError("T-Play did not answer in time")
        ok, value = box[0]
        if not ok:
            raise value
        return value

    def post(self, func):
        """Run func on the window's thread without waiting for it."""
        self.call.emit((func, [], threading.Event()))


class Server(ThreadingHTTPServer):
    # On Windows "reuse address" lets a second program take a port that is already in use, so two zone windows
    # would answer on the same port. Ask for the port to ourselves there instead.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer.server_bind: it looks up this computer's network name, which can take half a
        # minute on some networks (and the window waits for it).
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "t-play", self.server_address[1]


PIN_HEADER = "X-TPlay-PIN"
# What each phone-remote role may do. Managers may also change the music.
STAFF_ACTIONS = ("play", "pause", "next", "previous", "volume", "mute")
MANAGER_ACTIONS = STAFF_ACTIONS + ("play_playlist", "play_stream", "announce")


def remote_page():
    from .remote_page import PAGE
    return PAGE.encode("utf-8")


def local_address():
    """This computer's address on the local network (for the phone remote link)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))      # picks the network card; sends nothing
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class ControlServer:
    """The small web service of one T-Play window. status() and command() run on the window's thread."""

    def __init__(self, key, status, command, ports=range(FIRST_PORT, LAST_PORT + 1), pins=None, host="0.0.0.0",
                 remote_command=None, alert=None):
        """pins: a function returning {pin: "staff" or "manager"} for the phone remote (or None: no remote).
        host: the network card address to listen on ("0.0.0.0": all of them).
        remote_command: what the phone remote's commands run (default: command); may refuse with PermissionError.
        alert: called with a text when too many wrong PINs have locked the phone remote for a while."""
        self.key = key
        self.pins = pins
        self.host = host or "0.0.0.0"
        self.alert = alert
        self.lock = threading.Lock()
        self.slow_lock = threading.Lock()
        self.failures = {}          # address -> [times of wrong PINs], to stop guessing
        self.all_failures = []      # times of wrong PINs from every address
        self.last_lock = 0.0
        self.sessions = {}          # token -> (role, expires, fingerprint of the PIN it was made with)
        self.seen = {}              # nonce -> time, for the signed requests of the last MAX_SKEW_S seconds
        self.bridge = Bridge()
        self.status_func, self.command_func = status, command
        self.remote_func = remote_command or command
        self.httpd = None
        server = self

        class Handler(BaseHTTPRequestHandler):
            nonce = None

            def log_message(self, *args):
                pass

            def _allowed(self, body=b""):
                """True for a request signed with the network key (and remembers its nonce for the answer)."""
                if not server.key:
                    return False
                fields = _parse_auth(self.headers.get(AUTH_HEADER, ""))
                if fields is None:
                    return False
                path, target = self.path, self.headers.get("Host", "")
                expected = _digest(server.key, "TPlay2", self.command, path, target, fields["ts"], fields["nonce"],
                                   hashlib.sha256(body).hexdigest())
                if not hmac.compare_digest(fields["sig"].encode(), expected.encode()):
                    return False
                if not self._meant_for_us(target):
                    return False
                self.skew = int(_clock()) - int(fields["ts"])        # (a right signature: the caller holds the key)
                if not server.fresh(fields["ts"], fields["nonce"]):
                    return False
                self.nonce = fields["nonce"]
                return True

            skew = None

            def _meant_for_us(self, target):
                """The signed target must be this player: its port, and (for a numeric address) the address the
                connection really came in on."""
                host, _, port = target.rpartition(":")
                if not port.isdigit() or int(port) != server.port:
                    return False
                try:
                    import ipaddress
                    ipaddress.ip_address(host.strip("[]"))
                except ValueError:
                    return True                                  # a name: only the port can be checked
                return host.strip("[]") == self.connection.getsockname()[0].replace("::ffff:", "")

            def _deny(self):
                """401: wrong key, an old player, or a clock that is off (said only to a caller that holds the key)."""
                data = {"error": "wrong network key", "time": int(_clock())}
                if self.skew is not None and abs(self.skew) > MAX_SKEW_S:
                    data.update(error="clock differs by %d minutes" % round(abs(self.skew) / 60),
                                clock_diff_s=self.skew)
                self._reply(401, data)

            def _reply(self, code, data):
                body = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if self.nonce and code == 200:
                    self.send_header(PROOF_HEADER, proof_of(server.key, self.nonce, body))
                self.end_headers()
                self.wfile.write(body)

            def _read_body(self, limit):
                length = min(int(self.headers.get("Content-Length") or 0), limit)
                return self.rfile.read(length) if length > 0 else b""

            def _role(self):
                """The phone-remote role of this request (session token, or a PIN), or None."""
                if server.pins is None:
                    return None
                token = self.headers.get(SESSION_HEADER, "")
                if token:
                    return server.session_role(token)
                return server.check_pin(self.client_address[0], self.headers.get(PIN_HEADER, ""))

            def _remote(self):
                role = self._role()
                if role is None:
                    self._reply(401, {"error": "Wrong PIN (or too many tries: wait a minute)."})
                return role

            def _remote_status(self, role):
                status = dict(server.bridge.run(server.status_func), role=role)
                if role != "manager":
                    status.pop("playlists", None)
                    status.pop("streams", None)
                return status

            def do_GET(self):
                if self.path in ("/", "/remote") and server.pins is not None:
                    page = remote_page()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(page)
                    return
                if self.path == "/remote/status" and server.pins is not None:
                    role = self._remote()
                    if role:
                        try:
                            self._reply(200, self._remote_status(role))
                        except Exception as error:
                            self._reply(500, {"error": str(error)})
                    return
                if self.path != "/status":
                    return self._reply(404, {"error": "not found"})
                if not self._allowed():
                    return self._deny()
                try:
                    self._reply(200, server.bridge.run(server.status_func))
                except Exception as error:
                    self._reply(500, {"error": str(error)})

            def do_POST(self):
                if self.path == "/remote/login" and server.pins is not None:
                    if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                        return self._reply(415, {"error": "Send the PIN as application/json."})   # not counted
                    origin = self.headers.get("Origin")
                    if origin and urlparse(origin).netloc != self.headers.get("Host", ""):
                        return self._reply(403, {"error": "Not from this page."})
                    try:
                        given = str(json.loads(self._read_body(1024) or b"{}").get("pin", ""))
                    except (ValueError, AttributeError):
                        given = ""
                    role = server.check_pin(self.client_address[0], given)
                    if role is None:
                        return self._reply(401, {"error": "Wrong PIN (or too many tries: wait a minute)."})
                    return self._reply(200, dict(server.new_session(role, given), role=role))
                if self.path == "/remote/command" and server.pins is not None:
                    role = self._remote()
                    if not role:
                        return
                    try:
                        data = json.loads(self._read_body(16 * 1024) or b"{}")
                        action, value = str(data.get("action", "")), data.get("value")
                        allowed = MANAGER_ACTIONS if role == "manager" else STAFF_ACTIONS
                        if action not in allowed:
                            return self._reply(403, {"error": "Your PIN may not do that."})
                        server.bridge.run(lambda: server.remote_func(action, value))
                        self._reply(200, self._remote_status(role))
                    except PermissionError as error:
                        self._reply(403, {"error": str(error)})
                    except Exception as error:
                        self._reply(400, {"error": str(error)})
                    return
                if self.path != "/command":
                    return self._reply(404, {"error": "not found"})
                try:
                    body = self._read_body(64 * 1024)
                except ValueError:
                    return self._reply(400, {"error": "bad request"})
                if not self._allowed(body):
                    return self._deny()
                try:
                    data = json.loads(body or b"{}")
                    action, value = str(data.get("action", "")), data.get("value")
                    self._reply(200, server.bridge.run(lambda: server.command_func(action, value)))
                except Exception as error:
                    self._reply(400, {"error": str(error)})

        for port in ports:
            try:
                self.httpd = Server((self.host, port), Handler)
                break
            except OSError:
                continue
        if self.httpd is None:
            raise OSError("No free network port for zone control (%d-%d)." % (ports[0], ports[-1]))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    # ---- signed requests ----------------------------------------------------

    def fresh(self, ts, nonce):
        """True the first time a signed request with this nonce arrives, and only while its time is near ours."""
        now = _clock()
        if abs(now - int(ts)) > MAX_SKEW_S:
            return False
        with self.lock:
            for old in [n for n, t in self.seen.items() if now - t > MAX_SKEW_S * 2]:
                del self.seen[old]
            if nonce in self.seen or len(self.seen) > 20000:
                return False
            self.seen[nonce] = now
        return True

    # ---- PINs, sessions -----------------------------------------------------

    def check_pin(self, ip, given):
        """The role of a PIN, or None. Wrong PINs are counted per address (5 a minute; past that the PIN is not even
        looked at). Wrong PINs from all addresses together past PIN_TRIES_ALL a minute do not lock anybody out (that
        would let one guesser block the staff): each try then waits its turn, one a second, and a warning is shown."""
        if self.pins is None:
            return None
        now = _clock()
        slow = False
        with self.lock:
            if len(self.failures) > 2000:            # addresses that tried long ago are forgotten
                for gone in [a for a, ts in self.failures.items() if not any(now - t < 60 for t in ts)]:
                    del self.failures[gone]
            recent = [t for t in self.failures.get(ip, []) if now - t < 60]
            if len(recent) >= PIN_TRIES_PER_ADDRESS:
                self.failures[ip] = recent
                return None
            self.all_failures = [t for t in self.all_failures if now - t < 60]
            if len(self.all_failures) >= PIN_TRIES_ALL:
                slow = True
                if now - self.last_lock > 60:
                    self.last_lock = now
                    if self.alert:
                        try:
                            self.alert("Many wrong PINs were tried on the phone remote within a minute. Someone on "
                                       "this network may be guessing PINs; tries are now slowed down.")
                        except Exception:
                            pass
            recent.append(now)                       # counted first: parallel guesses cannot share one slot
            self.failures[ip] = recent
            self.all_failures.append(now)
        if slow:
            with self.slow_lock:                     # one try a second for everybody
                _sleep(PIN_SLOWDOWN_S)
        with self.lock:
            role = None
            for pin, pin_role in self.pins().items():
                if pin and hmac.compare_digest(str(given).encode(), pin.encode()):
                    role = pin_role
            if role is not None:                     # a right PIN is not a failure
                if now in recent:
                    recent.remove(now)
                if now in self.all_failures:
                    self.all_failures.remove(now)
            return role

    def new_session(self, role, pin):
        """A random token for a phone that gave the right PIN: it is sent instead of the PIN from then on."""
        now = _clock()
        token = secrets.token_urlsafe(24)
        with self.lock:
            for old in [t for t, (_r, expires, _f) in self.sessions.items() if expires < now]:
                del self.sessions[old]
            while len(self.sessions) >= MAX_SESSIONS:
                del self.sessions[min(self.sessions, key=lambda t: self.sessions[t][1])]
            self.sessions[token] = (role, now + SESSION_HOURS * 3600, hashlib.sha256(pin.encode()).hexdigest())
        return {"token": token, "hours": SESSION_HOURS}

    def session_role(self, token):
        """The role of a session token, while it has not expired and its PIN is still one of the PINs."""
        now = _clock()
        with self.lock:
            entry = next((e for t, e in self.sessions.items() if hmac.compare_digest(t.encode(), token.encode())), None)
            if entry is None or entry[1] < now:
                return None
            role, _expires, fingerprint = entry
        for pin, pin_role in self.pins().items():
            if pin and pin_role == role and hmac.compare_digest(hashlib.sha256(pin.encode()).hexdigest(), fingerprint):
                return role
        return None

    def close(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


def announce(info, port, targets=("255.255.255.255", "127.0.0.1")):
    """Tell controllers on this network that this player exists (one small UDP message)."""
    message = json.dumps(dict(info, tplay=1, port=port)).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            try:
                sock.sendto(message, (target, DISCOVERY_PORT))
            except OSError:
                pass
    finally:
        sock.close()


def parse_announcement(data, sender_ip):
    """(address, info) from a received announcement, or None."""
    try:
        info = json.loads(bytes(data).decode("utf-8"))
        port = int(info["port"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if info.get("tplay") != 1 or not FIRST_PORT <= port <= LAST_PORT:
        return None
    return "%s:%d" % (sender_ip, port), info


def normalise_address(text):
    """"10.0.0.5" -> "10.0.0.5:47810"; "host:47811" stays. None if it is not an address."""
    text = text.strip().replace("http://", "").rstrip("/")
    if not text or " " in text:
        return None
    host, _, port = text.rpartition(":") if text.count(":") == 1 else (text, "", "")
    if not port:
        return "%s:%d" % (text, FIRST_PORT)
    try:
        number = int(port)
    except ValueError:
        return None
    return "%s:%d" % (host, number) if host and 0 < number < 65536 else None


_offsets = {}       # address -> seconds to add to this computer's clock when signing for that zone (learned from it)


def clock_offset(address):
    return _offsets.get(address, 0)


def request(address, key, path="/status", body=None, timeout=3.0):
    """Ask a player something. Returns its answer (a dict); raises on any problem.

    The key is not sent: the request is signed with it, and the answer must carry the player's own signature
    (so a computer that only announced itself on the network, and does not hold the key, is not believed).
    When the player's clock is far from this computer's it says so (and tells its time, which only a caller that
    holds the key hears): the request is signed again with that player's time. The answer then has "clock_diff_s"."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    method = "POST" if data is not None else "GET"
    for attempt in (1, 2):
        auth = sign_request(key, method, path, data or b"", now=_local_clock() + _offsets.get(address, 0), target=address)
        nonce = auth.split("nonce=")[1].split(";")[0]
        req = urllib.request.Request("http://%s%s" % (address, path), data=data,
                                     headers={AUTH_HEADER: auth, "Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a web proxy
        try:
            with opener.open(req, timeout=timeout) as response:
                raw = response.read(1024 * 1024)
                proof = response.headers.get(PROOF_HEADER, "")
            break
        except urllib.error.HTTPError as error:
            if error.code != 401:
                raise
            try:
                said = json.loads(error.read(10000).decode("utf-8") or "{}")
            except ValueError:
                said = {}
            if "clock_diff_s" in said and isinstance(said.get("time"), int):
                minutes = round(abs(said["clock_diff_s"]) / 60)
                if attempt == 1:
                    _offsets[address] = said["time"] - int(_local_clock())
                    continue
                raise PermissionError("The clock of the zone at %s differs from this computer's by %d minutes. Set "
                                      "both computers' clocks to automatic time." % (address, minutes))
            raise PermissionError("This zone uses a different network key (or an older T-Play: update every "
                                  "computer).")
    if not proof or not hmac.compare_digest(proof.encode(), proof_of(key, nonce, raw).encode()):
        raise PermissionError("This computer did not prove that it knows the network key, so it is not a zone "
                              "of this business (or it runs an older T-Play: update every computer).")
    answer = json.loads(raw.decode("utf-8"))
    if isinstance(answer, dict) and abs(_offsets.get(address, 0)) > 120:
        answer["clock_diff_s"] = -_offsets[address]              # this computer's clock minus the zone's
    return answer


def command(address, key, action, value=None, timeout=4.0):
    return request(address, key, "/command", {"action": action, "value": value}, timeout)


def info_line(version=__version__):
    return {"version": version}


def call_waiting(func, timeout=10.0):
    """Run func (a network request) on another thread, keeping this window responsive until it answers.

    Needed because a zone in this same program answers on this thread (see Bridge)."""
    box = []

    def work():
        try:
            box.append((True, func()))
        except Exception as error:
            box.append((False, error))
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.timeout.connect(lambda: loop.quit() if box or not thread.is_alive() else None)
    timer.start(15)
    deadline = QtCore.QDeadlineTimer(int(timeout * 1000))
    while not box and not deadline.hasExpired():
        loop.exec()
    timer.stop()
    if not box:
        raise TimeoutError("No answer in time.")
    ok, value = box[0]
    if not ok:
        raise value
    return value
