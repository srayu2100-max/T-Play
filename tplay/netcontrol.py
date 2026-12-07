"""Zone control over the network.

Player side: when "zone control" is on, each T-Play window runs a small web service (ports 47810-47909)
that answers status questions and play / pause / volume / change-music commands, but only when the request
carries the business's network key. It also announces itself on the local network every few seconds
(UDP broadcast to port 47800), so controllers find it without typing addresses.

Controller side: the Zone controller page listens for those announcements, adds outlets typed in by address
(for other buildings, reachable over a VPN), asks every player for its status every few seconds, and sends
commands.

The connection is plain HTTP inside your own network, guarded by the key; use a VPN between buildings.
"""

import hmac
import json
import secrets
import socket
import threading
import urllib.error
import urllib.request
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6 import QtCore

from . import __version__

DISCOVERY_PORT = 47800
FIRST_PORT, LAST_PORT = 47810, 47909
KEY_HEADER = "X-TPlay-Key"
ANNOUNCE_EVERY_MS = 5000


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
            box.append((False, str(error)))
        done.set()

    def run(self, func, timeout=5.0):
        box, done = [], threading.Event()
        self.call.emit((func, box, done))
        if not done.wait(timeout):
            raise TimeoutError("T-Play did not answer in time")
        ok, value = box[0]
        if not ok:
            raise RuntimeError(value)
        return value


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

    def __init__(self, key, status, command, ports=range(FIRST_PORT, LAST_PORT + 1), pins=None):
        """pins: a function returning {pin: "staff" or "manager"} for the phone remote (or None: no remote)."""
        self.key = key
        self.pins = pins
        self.failures = {}          # address -> [times of wrong PINs], to stop guessing
        self.bridge = Bridge()
        self.status_func, self.command_func = status, command
        self.httpd = None
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _allowed(self):
                given = self.headers.get(KEY_HEADER, "")
                return bool(server.key) and hmac.compare_digest(given.encode(), server.key.encode())

            def _reply(self, code, data):
                body = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _role(self):
                """The phone-remote role of this request's PIN, or None (after too many wrong PINs too)."""
                import time
                if server.pins is None:
                    return None
                ip = self.client_address[0]
                recent = [t for t in server.failures.get(ip, []) if time.time() - t < 60]
                server.failures[ip] = recent
                if len(recent) >= 5:
                    return None
                given = self.headers.get(PIN_HEADER, "")
                for pin, role in server.pins().items():
                    if pin and hmac.compare_digest(given.encode(), pin.encode()):
                        return role
                recent.append(time.time())
                return None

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
                    return self._reply(401, {"error": "wrong network key"})
                try:
                    self._reply(200, server.bridge.run(server.status_func))
                except Exception as error:
                    self._reply(500, {"error": str(error)})

            def do_POST(self):
                if self.path == "/remote/command" and server.pins is not None:
                    role = self._remote()
                    if not role:
                        return
                    try:
                        length = min(int(self.headers.get("Content-Length") or 0), 16 * 1024)
                        data = json.loads(self.rfile.read(length) or b"{}")
                        action, value = str(data.get("action", "")), data.get("value")
                        allowed = MANAGER_ACTIONS if role == "manager" else STAFF_ACTIONS
                        if action not in allowed:
                            return self._reply(403, {"error": "Your PIN may not do that."})
                        server.bridge.run(lambda: server.command_func(action, value))
                        self._reply(200, self._remote_status(role))
                    except Exception as error:
                        self._reply(400, {"error": str(error)})
                    return
                if self.path != "/command":
                    return self._reply(404, {"error": "not found"})
                if not self._allowed():
                    return self._reply(401, {"error": "wrong network key"})
                try:
                    length = min(int(self.headers.get("Content-Length") or 0), 64 * 1024)
                    data = json.loads(self.rfile.read(length) or b"{}")
                    action, value = str(data.get("action", "")), data.get("value")
                    self._reply(200, server.bridge.run(lambda: server.command_func(action, value)))
                except Exception as error:
                    self._reply(400, {"error": str(error)})

        for port in ports:
            try:
                self.httpd = Server(("0.0.0.0", port), Handler)
                break
            except OSError:
                continue
        if self.httpd is None:
            raise OSError("No free network port for zone control (%d-%d)." % (ports[0], ports[-1]))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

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


def request(address, key, path="/status", body=None, timeout=3.0):
    """Ask a player something. Returns its answer (a dict); raises on any problem."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request("http://%s%s" % (address, path), data=data,
                                 headers={KEY_HEADER: key, "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a web proxy
    try:
        with opener.open(req, timeout=timeout) as response:
            return json.loads(response.read(1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise PermissionError("This zone uses a different network key.")
        raise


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
