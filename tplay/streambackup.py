"""Offline backup for live streams (owner, 8 Dec 2026).

While a live stream plays, T-Play records it in pieces of SEGMENT_S seconds and keeps the last few hours (10 by
default). When the internet drops, the zone plays the recording instead of going silent, and goes back to the
live stream as soon as it answers again.

The pieces are locked to T-Play on this computer: each is encrypted with a key made from a secret kept in T-Play's
own folder and this computer's identity, and is checked before it plays. A copy taken to another computer, or
opened in another player, does not play. This stops ordinary copying; it is not unbreakable for someone with full
control of this computer and the know-how.

Only use it where the venue's licence for the stream allows recording and replaying it: it is off until switched on.
Only plain internet-radio links (Icecast / Shoutcast, MP3 / AAC over http or https) can be recorded.
"""

import hashlib
import hmac
import http.client
import json
import os
import platform
import re
import secrets
import struct
import threading
import time
import uuid
from urllib.parse import urlparse

from PySide6 import QtCore

from .net import ssl_context
from .playlist import USER_AGENT

SEGMENT_S = 300                 # one piece = 5 minutes
MAGIC = b"TPB1"
SCHEME = "tplay-backup:"        # how a recorded piece appears in the queue
MAX_META_INTERVAL = 256 * 1024
SUFFIX = ".tpb"


# ---- the lock ----------------------------------------------------------------------------------------------------

def _machine_id():
    """Something that differs between computers and stays the same on this one."""
    parts = [platform.node(), str(uuid.getnode())]
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(path, encoding="utf-8") as f:
                parts.append(f.read().strip())
                break
        except OSError:
            pass
    if platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                parts.append(str(winreg.QueryValueEx(key, "MachineGuid")[0]))
        except OSError:
            pass
    if platform.system() == "Darwin":
        try:
            import subprocess
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True,
                                 timeout=5).stdout
            match = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
            if match:
                parts.append(match.group(1))
        except Exception:
            pass
    return "|".join(parts).encode("utf-8")


def computer_key(folder):
    """This computer's key for the recordings in folder (made the first time)."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "key")
    try:
        with open(path, "rb") as f:
            secret = f.read()
    except OSError:
        secret = b""
    if len(secret) != 32:
        secret = secrets.token_bytes(32)
        with open(path, "wb") as f:
            f.write(secret)
    return hashlib.blake2b(secret + _machine_id(), digest_size=32, person=b"T-Play backup").digest()


def _keystream_xor(key, nonce, data):
    block = 64
    pad = b"".join(hashlib.blake2b(nonce + struct.pack(">Q", n), key=key, digest_size=block).digest()
                   for n in range((len(data) + block - 1) // block))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(len(data), "big") if data else b""


def seal(key, header, audio):
    """Encrypt and sign one piece: header (a dict) and the audio bytes."""
    nonce = secrets.token_bytes(16)
    head = json.dumps(header).encode("utf-8")
    plain = struct.pack(">I", len(head)) + head + audio
    body = _keystream_xor(key, nonce, plain)
    tag = hmac.new(key, MAGIC + nonce + body, hashlib.sha256).digest()
    return MAGIC + nonce + body + tag


def unseal(key, data):
    """(header, audio) of a piece, or None if it is not one of this computer's pieces or was changed."""
    if len(data) < 4 + 16 + 4 + 32 or data[:4] != MAGIC:
        return None
    nonce, body, tag = data[4:20], data[20:-32], data[-32:]
    if not hmac.compare_digest(tag, hmac.new(key, MAGIC + nonce + body, hashlib.sha256).digest()):
        return None
    plain = _keystream_xor(key, nonce, body)
    (size,) = struct.unpack(">I", plain[:4])
    try:
        header = json.loads(plain[4:4 + size].decode("utf-8"))
    except ValueError:
        return None
    return header, plain[4 + size:]


# ---- where the pieces are --------------------------------------------------------------------------------------

def stream_folder(base, url):
    return os.path.join(base, hashlib.sha1(url.encode("utf-8")).hexdigest()[:16])


def pieces(base, url):
    """Recorded pieces of a stream, oldest first: [(start time, path)]."""
    folder = stream_folder(base, url)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(SUFFIX))
    except OSError:
        return []
    out = []
    for name in names:
        try:
            out.append((int(name[:-len(SUFFIX)]), os.path.join(folder, name)))
        except ValueError:
            pass
    return out


def saved_seconds(base, url):
    return len(pieces(base, url)) * SEGMENT_S


def prune(base, keep_hours, now=None):
    """Delete pieces older than keep_hours, of every stream."""
    limit = (now or time.time()) - keep_hours * 3600
    try:
        folders = [os.path.join(base, n) for n in os.listdir(base)]
    except OSError:
        return
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.endswith(SUFFIX):
                try:
                    if int(name[:-len(SUFFIX)]) < limit:
                        os.remove(os.path.join(folder, name))
                except (ValueError, OSError):
                    pass


def can_record(url):
    parts = urlparse(url or "")
    return parts.scheme in ("http", "https") and not parts.path.lower().endswith((".m3u8", ".m3u", ".pls"))


def queue_source(path):
    return SCHEME + path


def is_backup(source):
    return str(source).startswith(SCHEME)


def path_of(source):
    return str(source)[len(SCHEME):]


# ---- the recorder ------------------------------------------------------------------------------------------------

class Recorder(QtCore.QObject):
    """Records one stream in the background while it plays. state: "off", "recording", "offline", "unsupported"."""

    changed = QtCore.Signal(str)

    def __init__(self, base, parent=None):
        super().__init__(parent)
        self.base = base
        self.url = ""
        self.station = ""
        self.state = "off"
        self.keep_hours = 10
        self._stop = threading.Event()
        self._thread = None
        self.connected_since = 0.0

    def record(self, url, keep_hours=10):
        """Record url (or stop, for ""). Recording the same url again changes nothing."""
        self.keep_hours = keep_hours
        if url == self.url and self._thread and self._thread.is_alive():
            return
        self.stop()
        self.url = url or ""
        if not self.url:
            return
        if not can_record(self.url):
            self._set("unsupported")
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self.url, self._stop), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.url = ""
        self._set("off")

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.changed.emit(state)

    def _run(self, url, stop):
        key = computer_key(self.base)
        folder = stream_folder(self.base, url)
        os.makedirs(folder, exist_ok=True)
        wait = 5
        while not stop.is_set():
            try:
                self._record_once(url, key, folder, stop)
                wait = 5
            except Exception:
                pass
            if stop.is_set():
                break
            self._set("offline")
            stop.wait(wait)
            wait = min(60, wait * 2)

    def _record_once(self, url, key, folder, stop):
        parts = urlparse(url)
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        if parts.scheme == "https":
            conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=10, context=ssl_context())
        else:
            conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
        try:
            conn.request("GET", path, headers={"Icy-MetaData": "1", "User-Agent": USER_AGENT})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader("location"):
                conn.close()
                return self._record_once(response.getheader("location"), key, folder, stop)
            if response.status != 200:
                raise OSError("stream answered %d" % response.status)
            mime = (response.getheader("content-type") or "audio/mpeg").split(";")[0].strip().lower()
            if not mime.startswith("audio/") and mime not in ("application/ogg", "application/octet-stream"):
                self._set("unsupported")
                stop.set()
                return
            try:
                interval = int(response.getheader("icy-metaint") or 0)
            except ValueError:
                interval = 0
            if not 0 < interval <= MAX_META_INTERVAL:
                interval = 0
            self.station = (response.getheader("icy-name") or "").strip()
            self._set("recording")
            self.connected_since = time.time()
            audio, songs, start = bytearray(), [], time.time()
            left = interval
            while not stop.is_set():
                want = min(16384, left) if interval else 16384
                chunk = response.read(want)
                if not chunk:
                    raise OSError("stream ended")
                audio += chunk
                if interval:
                    left -= len(chunk)
                    if left == 0:
                        length = response.read(1)
                        if not length:
                            raise OSError("stream ended")
                        block = response.read(length[0] * 16) if length[0] else b""
                        match = re.search(rb"StreamTitle='(.*?)';", block, re.S)
                        if match and match.group(1).strip():
                            title = match.group(1).decode("utf-8", "replace").strip()
                            if not songs or songs[-1][1] != title:
                                songs.append([round(time.time() - start), title])
                        left = interval
                if time.time() - start >= SEGMENT_S:
                    self._save(key, folder, url, mime, start, songs, bytes(audio))
                    audio, songs, start = bytearray(), songs[-1:] and [[0, songs[-1][1]]], time.time()
        finally:
            conn.close()

    def _save(self, key, folder, url, mime, start, songs, audio):
        header = {"url": url, "station": self.station, "mime": mime, "start": int(start),
                  "seconds": SEGMENT_S, "songs": songs}
        path = os.path.join(folder, "%d%s" % (int(start), SUFFIX))
        with open(path + ".part", "wb") as f:
            f.write(seal(key, header, audio))
        os.replace(path + ".part", path)
        prune(self.base, self.keep_hours)


def extension_for(mime):
    return {"audio/aac": ".aac", "audio/aacp": ".aac", "audio/x-aac": ".aac", "audio/ogg": ".ogg",
            "application/ogg": ".ogg", "audio/opus": ".opus", "audio/flac": ".flac"}.get(mime, ".mp3")
