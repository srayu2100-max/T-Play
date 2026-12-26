"""Offline backup for live streams (owner, 8 Dec 2026).

While a live stream plays, Pulse records it in pieces of SEGMENT_S seconds and keeps the last 700 minutes by
default. When the internet drops, the zone plays the recording instead of going silent, and goes back to the
live stream as soon as it answers again.

The pieces are locked to Pulse on this computer: each is encrypted with a key made from a secret kept in Pulse's
own folder and this computer's identity, and is checked before it plays. A copy taken to another computer, or
opened in another player, does not play. This stops ordinary copying; it is not unbreakable for someone with full
control of this computer and the know-how.

Only use it where the venue's licence for the stream allows recording and replaying it: it is off until switched on.
Only plain internet-radio links (Icecast / Shoutcast, MP3 / AAC over http or https) can be recorded.
"""

import hashlib
import hmac
import http.server
import json
import os
import platform
import re
import secrets
import struct
import threading
import time
from urllib.parse import urlparse

from PySide6 import QtCore

from .net import redirect_target, stream_connection
from .playlist import USER_AGENT

SEGMENT_S = 60                  # one piece = 1 minute (short, so delay mode can stay only a few minutes behind)
MAGIC = b"TPB1"
SCHEME = "tplay-backup:"        # how a recorded piece appears in the queue
MAX_META_INTERVAL = 256 * 1024
MAX_REDIRECTS = 5               # redirects followed for one connection (smooth.py does the same)
MAX_NON_AUDIO = 5               # answers in a row that are not audio before a stream is given up
SUFFIX = ".tpb"


# ---- the lock ----------------------------------------------------------------------------------------------------

_machine_id_cache = None


def _machine_id():
    """The machine id, read once (it runs ioreg on a Mac, and the key is made often)."""
    global _machine_id_cache
    if _machine_id_cache is None:
        _machine_id_cache = _read_machine_id()
    return _machine_id_cache


def _read_machine_id():
    """Something that differs between computers and stays the same on this one.

    Only the operating system's own machine id is used. The computer's name and the first network adapter's address
    (uuid.getnode) are not: renaming the PC or plugging in a dock changes them, and some computers give a random
    number each run, which made every recording unreadable. The computer's name is a last resort."""
    parts = []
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
    if not any(parts):
        parts = [platform.node()]
    return "|".join(parts).encode("utf-8")


def computer_key(folder):
    """This computer's key for the recordings in folder (made the first time)."""
    from .settings import harden_file, open_private, private_dir
    private_dir(folder)
    path = os.path.join(folder, "key")
    try:
        with open(path, "rb") as f:
            secret = f.read()
    except OSError:
        secret = b""
    if len(secret) != 32:
        secret = secrets.token_bytes(32)
        with open_private(path, "wb") as f:
            f.write(secret)
    else:
        harden_file(path)
    # "T-Play backup" is part of the key: it stays as it was, or every recording made before the rename would stop playing.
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


def readable(key, path):
    """True if the piece at path was sealed with this key (its signature fits)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return False
    return unseal(key, data) is not None


def ensure_key_id(base):
    """When this computer's key is not the one the recordings were made with (the first start after an update that
    changed the key, or another machine id), delete the pieces that cannot be read, once: they can never play, and
    each would cost the delay server time. The key's fingerprint is kept in key.id."""
    key = computer_key(base)
    ident = hashlib.blake2b(key, digest_size=8, person=b"tpb-id").hexdigest()
    path = os.path.join(base, "key.id")
    try:
        with open(path, encoding="ascii") as f:
            if f.read().strip() == ident:
                return False
    except OSError:
        pass
    try:
        folders = [os.path.join(base, n) for n in os.listdir(base)]
    except OSError:
        folders = []
    for folder in folders:
        if os.path.isdir(folder):
            for name in os.listdir(folder):
                if name.endswith(SUFFIX) and not readable(key, os.path.join(folder, name)):
                    try:
                        os.remove(os.path.join(folder, name))
                    except OSError:
                        pass
    try:
        with open(path, "w", encoding="ascii") as f:
            f.write(ident)
    except OSError:
        pass
    return True


def usable_pieces(base, url):
    """pieces(), but only when the newest one can be read with this computer's key. When it cannot (the recordings
    were made with another key), the unreadable pieces are deleted: they can never play, and delay mode and the
    offline backup must not be promised on them."""
    ensure_key_id(base)
    found = pieces(base, url)
    if not found:
        return []
    key = computer_key(base)
    if readable(key, found[-1][1]) and (len(found) < 2 or readable(key, found[0][1])):
        return found
    good = []
    for start, path in found:
        if readable(key, path):
            good.append((start, path))
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    return good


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
        self.link = ""              # the link recorded: the stream's own, or its low-data link
        self.kbps = 0               # the quality coming in (kbit/s), from the station or measured
        self.drops = []             # when the connection dropped (times), for the status and Auto quality
        self.last_error = ""        # why the stream could not be recorded (for the log and for Talio)
        self._non_audio = 0

    def record(self, url, keep_hours=10, link=None):
        """Record the stream url (or stop, for ""), from link if given (a lower-quality link of the same stream:
        its minutes go with the stream's own, so delay mode carries on). The same again changes nothing."""
        self.keep_hours = keep_hours
        link = link or url
        if url == self.url and link == self.link and self._thread and self._thread.is_alive():
            return
        self.stop()
        self._non_audio, self.last_error = 0, ""
        self.url, self.link = url or "", link or ""
        if not self.url:
            return
        if not can_record(self.link):
            self._set("unsupported")
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self.url, self._stop, self.link), daemon=True)
        self._thread.start()

    def drops_since(self, seconds):
        limit = time.time() - seconds
        return sum(1 for t in self.drops if t >= limit)

    def info(self):
        """For the status line and Talio."""
        return {"state": self.state, "kbps": self.kbps, "station": self.station, "link": self.link,
                "drops_hour": self.drops_since(3600), "drops_today": self.drops_since(86400),
                "error": self.last_error}

    def stop(self):
        self._stop.set()
        self.url = self.link = ""
        self._set("off")

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.changed.emit(state)

    def _run(self, url, stop, link=None):
        key = computer_key(self.base)
        ensure_key_id(self.base)
        folder = stream_folder(self.base, url)
        os.makedirs(folder, exist_ok=True)
        wait = 5
        while not stop.is_set():
            try:
                self._record_once(link or url, key, folder, stop)
                wait = 5
            except Exception as error:
                reason = "%s" % (error or type(error).__name__)
                if reason != self.last_error:
                    self.last_error = reason
                    from . import applog
                    applog.write("Recording %s: %s" % (re.sub(r"[?#].*", "", url), reason))
            if self._non_audio >= MAX_NON_AUDIO and not stop.is_set():
                self._set("unsupported")
                stop.set()
                break
            if not stop.is_set() and self.state == "recording":
                self.drops = [t for t in self.drops if t >= time.time() - 86400] + [time.time()]
            if stop.is_set():
                break
            self._set("offline")
            stop.wait(wait)
            wait = min(60, wait * 2)

    def _record_once(self, url, key, folder, stop, hops=0):
        parts = urlparse(url)
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        conn = stream_connection(parts)
        try:
            conn.request("GET", path, headers={"Icy-MetaData": "1", "User-Agent": USER_AGENT})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader("location"):
                conn.close()
                if hops >= MAX_REDIRECTS:
                    raise OSError("too many redirects")
                return self._record_once(redirect_target(url, response.getheader("location")), key, folder, stop,
                                         hops + 1)
            if response.status != 200:
                raise OSError("stream answered %d" % response.status)
            mime = (response.getheader("content-type") or "audio/mpeg").split(";")[0].strip().lower()
            if not mime.startswith("audio/") and mime not in ("application/ogg", "application/octet-stream"):
                self._non_audio += 1            # a login page or an error page: try again, give up after a few
                raise OSError("answered %s, not audio" % (mime or "nothing"))
            self._non_audio = 0
            self.last_error = ""
            try:
                interval = int(response.getheader("icy-metaint") or 0)
            except ValueError:
                interval = 0
            if not 0 < interval <= MAX_META_INTERVAL:
                interval = 0
            self.station = (response.getheader("icy-name") or "").strip()
            try:
                self.kbps = int((response.getheader("icy-br") or "0").split(",")[0])
            except ValueError:
                self.kbps = 0
            self._set("recording")
            self.connected_since = time.time()
            audio, songs, start = bytearray(), [], time.time()
            try:
                self._pump(response, interval, key, folder, url, mime, stop, audio, songs, start)
            finally:
                if len(self._audio) and time.time() - self._piece_start >= 5:     # keep what came before a drop
                    self._save(key, folder, url, mime, self._piece_start, self._songs, bytes(self._audio))
        finally:
            conn.close()

    def _pump(self, response, interval, key, folder, url, mime, stop, audio, songs, start):
        self._audio, self._songs, self._piece_start = audio, songs, start
        left = interval
        if True:  # noqa: SIM108 (kept at this depth for a small diff)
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
                    self._audio, self._songs, self._piece_start = audio, songs, start

    def _save(self, key, folder, url, mime, start, songs, audio):
        seconds = max(1, time.time() - start)
        if not self.kbps or self.kbps > 1000:
            self.kbps = round(len(audio) * 8 / 1000 / seconds)         # measured when the station does not say
        header = {"url": url, "station": self.station, "mime": mime, "start": int(start),
                  "seconds": max(1, round(time.time() - start)), "songs": songs}
        path = os.path.join(folder, "%d%s" % (int(start), SUFFIX))
        with open(path + ".part", "wb") as f:
            f.write(seal(key, header, audio))
        os.replace(path + ".part", path)
        prune(self.base, self.keep_hours)


def extension_for(mime):
    return {"audio/aac": ".aac", "audio/aacp": ".aac", "audio/x-aac": ".aac", "audio/ogg": ".ogg",
            "application/ogg": ".ogg", "audio/opus": ".opus", "audio/flac": ".flac"}.get(mime, ".mp3")


# ---- delay mode: the stream played a few minutes behind, from the recording ---------------------------------------

class DelayServer:
    """Serves a recorded stream back to Pulse's own player as one continuous stream, a few minutes behind live
    (owner, 8 Dec 2026: "streaming not stable, and internet not stable"). The player then never waits on the
    internet: short drops are covered by the minutes already recorded, and a long one carries on through the
    older recording until new minutes arrive. Only this computer, only Pulse: 127.0.0.1 and a random key."""

    LEAD_S = 8          # seconds of sound sent ahead of real time, like an internet radio's buffer

    def __init__(self, base):
        self.base = base
        self.token = secrets.token_urlsafe(16)
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                server.serve(self)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, stream_url, delay_minutes, ext=".mp3"):
        folder = os.path.basename(stream_folder(self.base, stream_url))
        return "http://127.0.0.1:%d/%s/%s/%d/live%s" % (self.httpd.server_address[1], self.token, folder,
                                                         int(delay_minutes), ext)

    @staticmethod
    def start_piece(found, delay_minutes, now=None):
        """Index of the piece to start from: the one that holds the moment delay_minutes ago (or the oldest)."""
        target = (now or time.time()) - delay_minutes * 60
        index = 0
        for i, (start, _path) in enumerate(found):
            if start <= target:
                index = i
        return index

    @staticmethod
    def next_piece(found, current, live_mark, replaying, delay_minutes, now=None):
        """(index of the piece after the one that started at current, live_mark, replaying).

        In order while newer minutes exist (live_mark = the newest played in order). When the newest was reached
        (the internet has been down longer than the delay) the recording up to live_mark plays again from its
        oldest minute, round and round; as soon as newer minutes than live_mark arrive, it goes back to
        delay_minutes behind live."""
        if not replaying:
            for i, (start, _p) in enumerate(found):
                if start > current:
                    return i, start, False
            return 0, live_mark, True
        if any(start > live_mark for start, _p in found):
            i = DelayServer.start_piece(found, delay_minutes, now)
            return i, max(live_mark, found[i][0]), False
        for i, (start, _p) in enumerate(found):
            if current < start <= live_mark:
                return i, live_mark, True
        return 0, live_mark, True

    def serve(self, handler):
        parts = handler.path.strip("/").split("/")
        if len(parts) != 4 or not hmac.compare_digest(parts[0], self.token) or not re.fullmatch(r"[0-9a-f]{16}", parts[1]):
            handler.send_error(404)
            return
        folder, delay = os.path.join(self.base, parts[1]), max(1, int(parts[2]) if parts[2].isdigit() else 3)
        key = computer_key(self.base)
        ensure_key_id(self.base)
        bad = set()                              # pieces that could not be read: left out of the listing

        def listing():
            try:
                names = sorted(n for n in os.listdir(folder) if n.endswith(SUFFIX))
            except OSError:
                return []
            out = []
            for name in names:
                try:
                    if name not in bad:
                        out.append((int(name[:-len(SUFFIX)]), os.path.join(folder, name)))
                except ValueError:
                    pass
            return out
        found = listing()
        if not found:
            handler.send_error(404)
            return
        index = self.start_piece(found, delay)
        first = None
        for start, path in found[index:]:
            try:
                with open(path, "rb") as f:
                    first = unseal(key, f.read())
            except OSError:
                first = None
            if first:
                break
        if first is None:
            handler.send_error(404)             # nothing in this folder can be read with this computer's key
            return
        mime = first[0].get("mime") or "audio/mpeg"
        handler.send_response(200)
        handler.send_header("Content-Type", mime)
        handler.send_header("Cache-Control", "no-cache, no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        clock, sent = time.time(), 0.0
        current, live_mark, replaying = found[index][0] - 1, found[index][0] - 1, False
        unreadable = 0
        while True:
            found = listing()
            if not found:
                return
            index, live_mark, replaying = self.next_piece(found, current, live_mark, replaying, delay)
            start, path = found[index]
            current = start
            try:
                with open(path, "rb") as f:
                    piece = unseal(key, f.read())
            except OSError:
                piece = None
            if not piece:
                # Never go round the pieces without a pause, and give up when a whole round could not be read.
                unreadable += 1
                bad.add(os.path.basename(path))
                if unreadable > len(found):
                    return
                time.sleep(0.2)
                continue
            unreadable = 0
            header, audio = piece
            seconds = max(1.0, float(header.get("seconds") or SEGMENT_S))
            rate = len(audio) / seconds                       # bytes per second of this piece
            step = max(1024, int(rate / 2))
            for at in range(0, len(audio), step):
                ahead = sent - (time.time() - clock)
                if ahead > self.LEAD_S:
                    time.sleep(ahead - self.LEAD_S)
                try:
                    handler.wfile.write(audio[at:at + step])
                    handler.wfile.flush()
                except OSError:
                    return                                     # the player stopped or moved on
                sent += min(step, len(audio) - at) / rate
