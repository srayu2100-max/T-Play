"""Several zones on one computer: each zone is its own T-Play window with its own settings folder
(queue, schedule, volume, sound output), started with  --zone NAME.

Zone folders live in <settings folder>/zones/<name>. The main window (no zone) uses the settings
folder itself. Copies of T-Play talk to each other through a local socket named after their folder
("show" brings a window forward, "quit" closes it), which is also how only one copy per zone runs.
"""

import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from .settings import config_dir

RESTART_FILE = "restart-after-update.json"
UPDATE_LOCK = "update.lock"


def safe_name(name):
    """A zone name usable as a folder name: letters, digits, spaces, '-' and '_' (other characters become '-')."""
    name = re.sub(r"[^\w \-]", "-", str(name), flags=re.UNICODE).strip(" -")
    return re.sub(r"\s+", " ", name)[:40]


def base_dir():
    """The main settings folder, even when called from a zone."""
    return config_dir()


def zone_dir(zone, base=None):
    base = base or base_dir()
    return os.path.join(base, "zones", safe_name(zone)) if zone else base


def list_zones(base=None):
    """Names of the zones set up on this computer (not counting the main window)."""
    folder = os.path.join(base or base_dir(), "zones")
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return []
    return [n for n in names if os.path.isfile(os.path.join(folder, n, "settings.json"))]


def existing_zone(name, base=None):
    """The zone already set up on this computer whose name is `name` apart from the letter case, or "". "Lobby" and
    "lobby" are one folder on Windows (and on a Mac's usual disk), so they must not become two zones."""
    wanted = safe_name(name).lower()
    return next((z for z in list_zones(base) if z.lower() == wanted), "")


def instance_name(folder):
    """One local-socket name per user and settings folder."""
    # normcase: on Windows "Lobby" and "lobby" are the same folder, so they must be the same instance.
    key = "%s|%s" % (getpass.getuser(), os.path.normcase(os.path.abspath(folder)))
    return "t-play-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _ours(path):
    """True for a folder that belongs to this user and that no other user can add files to."""
    try:
        info = os.stat(path)
        return os.path.isdir(path) and info.st_uid == os.geteuid() and not info.st_mode & 0o022
    except (OSError, AttributeError):
        return False


def socket_name(folder):
    """What the single-copy socket of a settings folder is called. On Linux and macOS it is a file in a folder only
    this user can write to (the runtime folder, the settings folder or a private folder in the temporary folder),
    so another user of the computer cannot make the socket first and stop T-Play from ever starting. On Windows,
    and where no safe folder exists, it is a plain name."""
    name = instance_name(folder)
    if sys.platform == "win32":
        return name
    import tempfile
    bases = [os.environ.get("XDG_RUNTIME_DIR") or "", os.path.abspath(folder),
             os.path.join(tempfile.gettempdir(), "t-play-%d" % os.geteuid())]
    for base in bases:
        if base == bases[2] and not os.path.exists(base):
            try:
                os.mkdir(base, 0o700)
            except OSError:
                continue
        path = os.path.join(base, name + ".sock")
        if base and _ours(base) and len(path.encode("utf-8")) < 100:        # unix socket paths are short
            return path
    return name


def foreign_socket(name):
    """True when the socket file already there belongs to another user (it is then neither used nor trusted)."""
    if sys.platform == "win32" or os.sep not in name:
        return False
    try:
        return os.lstat(name).st_uid != os.geteuid()
    except OSError:
        return False


def launch_command(zone="", extra=()):
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        command = [sys.executable, "-m", "tplay"]
    if zone:
        command += ["--zone", zone]
    return command + list(extra)


def launch(zone="", extra=(), popen=subprocess.Popen):
    """Start (or, if it is already running, bring forward) the T-Play window for a zone."""
    return popen(launch_command(zone, extra), close_fds=True, stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def pid_alive(pid):
    """Is a process with this id still running? (Used by a restarted T-Play to wait for the old copy to exit.)"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102   # WAIT_TIMEOUT: still running
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_for_exit(pid, timeout=30.0, alive=pid_alive, sleep=time.sleep, clock=time.monotonic):
    """Wait until process `pid` has ended (T-Play started with --after-pid). True if it ended, False after `timeout`."""
    end = clock() + timeout
    while alive(pid):
        if clock() >= end:
            return False
        sleep(0.2)
    return True


def relaunch(pid, zone="", extra=(), popen=subprocess.Popen):
    """Start this zone's T-Play again as a new process that waits for process `pid` (this one) to exit first, so the
    one-copy-per-zone lock is free when it starts. Frozen build: the program itself; run from source: python -m tplay."""
    command = launch_command(zone, ["--after-pid", str(int(pid))] + list(extra))
    env = dict(os.environ)
    env.pop("_MEIPASS2", None)                       # a one-file build must unpack itself again, not reuse this copy's folder
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    kwargs = {"close_fds": True, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: outlives this copy
    else:
        kwargs["start_new_session"] = True
    return popen(command, **kwargs)


def send(folder, message, timeout_ms=800):
    """Send "show", "quit" or "ping" to the T-Play running on a settings folder. True if one was running.
    Waits until that copy has read the message (it then hangs up), so nothing is lost on any system."""
    from PySide6 import QtNetwork
    name = socket_name(folder)
    if foreign_socket(name):
        return False
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(timeout_ms):
        return False
    socket.write((message + "\n").encode("utf-8"))
    socket.waitForBytesWritten(timeout_ms)
    if socket.state() == QtNetwork.QLocalSocket.ConnectedState:
        socket.waitForDisconnected(max(timeout_ms, 2000))
    socket.abort()
    return True


def serve(server, on_message):
    """Answer messages sent with send(): call on_message(text) for each, then hang up."""
    def on_connection():
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            buffer = bytearray()

            def read(socket=socket, buffer=buffer):
                buffer.extend(bytes(socket.readAll()))
                if b"\n" in buffer:
                    text = bytes(buffer).split(b"\n", 1)[0].decode("utf-8", "replace").strip()
                    socket.disconnectFromServer()
                    on_message(text)
            socket.readyRead.connect(read)
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                read()
    server.newConnection.connect(on_connection)


def running_zones(base=None):
    """Zones (and "" for the main window) whose T-Play is running now."""
    base = base or base_dir()
    return [z for z in [""] + list_zones(base) if send(zone_dir(z, base), "ping")]


# ---- updating while several zones run ---------------------------------------------

def claim_update(base=None, stale_seconds=1800):
    """Only one copy installs an update. Returns True for the copy that should."""
    path = os.path.join(base or base_dir(), UPDATE_LOCK)
    try:
        if time.time() - os.path.getmtime(path) > stale_seconds:
            os.remove(path)
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except OSError:
        return False


def prepare_update(this_zone, base=None, sender=None):
    """Close the other running zones and remember them, so they start again after the update."""
    base = base or base_dir()
    sender = sender or send
    others = [z for z in [""] + list_zones(base) if z != this_zone and sender(zone_dir(z, base), "ping")]
    for zone in others:
        sender(zone_dir(zone, base), "quit")
    with open(os.path.join(base, RESTART_FILE), "w", encoding="utf-8") as f:
        json.dump({"zones": [this_zone] + others}, f)
    return others


def resume_after_update(base=None, launcher=None):
    """Called by the copy the updater restarts (the main window). Starts every zone that was running
    before the update. Returns (zones started, whether the main window was one of them)."""
    base = base or base_dir()
    launcher = launcher or launch
    path = os.path.join(base, RESTART_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            zones = [z for z in json.load(f).get("zones", []) if isinstance(z, str)]
    except (OSError, ValueError):
        return [], True
    for name in (path, os.path.join(base, UPDATE_LOCK)):
        try:
            os.remove(name)
        except OSError:
            pass
    started = [z for z in zones if z]
    for zone in started:
        launcher(zone, ["--autoplay"])
    return started, "" in zones
