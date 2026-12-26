"""Smooth live streams: a short buffer in memory (owner, 8 Dec 2026: "need to fix the unstable internet for the live
streaming, need the solution").

A live stream is played through Pulse's own little server on this computer (127.0.0.1, a random key). That server
reads the station all the time and keeps the last couple of minutes in memory. The player is fed from there,
`seconds` behind live. When the internet drops, the player keeps playing what is in memory while the server
reconnects in the background, within a second or two; when the station is back, the new sound is added to the
end. A drop shorter than the buffer is never heard. Nothing is written to disk: this is the same buffering every
internet radio player does, only longer. For drops longer than the buffer, delay mode (streambackup.py) plays from
the recording instead, when the stream's licence allows recording.
"""

import hmac
import http.server
import re
import secrets
import threading
import time
from urllib.parse import urlparse

from .net import redirect_target, stream_connection

USER_AGENT = "T-Play smooth stream"     # unchanged on purpose (as before the rename)
MAX_META_INTERVAL = 65536
DEFAULT_RATE = 16000             # bytes per second when the station does not say (128 kbit/s)
IDLE_STOP_S = 120                # a station nobody listens to is let go after this long
MAX_NON_AUDIO = 5                # this many answers in a row that are not audio (a login page, an error page): give up
DRY_WAIT_S = 45                  # how long a listener waits for the station to come back when the buffer is empty


def can_buffer(url):
    """Plain internet-radio links only (an HLS playlist or udp is played as it is)."""
    u = (url or "").lower()
    return u.startswith(("http://", "https://")) and ".m3u8" not in u and "/hls" not in u


class Feed:
    """One station, read all the time into memory."""

    def __init__(self, url, keep_s):
        self.url, self.keep_s = url, keep_s
        self.data, self.start = bytearray(), 0          # data[0] is byte number `start` of everything received
        self.cond = threading.Condition()
        self.mime, self.kbps, self.title = "audio/mpeg", 0, ""
        self.state = "connecting"                         # connecting, playing, reconnecting, unsupported
        self.drops, self.connected_at = [], 0.0
        self.listeners, self.last_used = 0, time.time()
        self.stop = threading.Event()
        self.last_error, self.non_audio = "", 0
        threading.Thread(target=self.run, daemon=True).start()

    def fail(self, reason):
        """Remember why the station could not be read, and write it to the log once for each new reason."""
        if reason != self.last_error:
            self.last_error = reason
            from . import applog
            applog.write("Smooth stream %s: %s" % (re.sub(r"[?#].*", "", self.url), reason))

    @property
    def end(self):
        return self.start + len(self.data)

    def rate(self):
        return self.kbps * 125 if 8 <= self.kbps <= 640 else DEFAULT_RATE

    def depth(self, pos):
        """Seconds of sound between a listener at byte `pos` and live."""
        return max(0.0, (self.end - pos) / self.rate())

    def run(self):
        try:
            self.loop()
        finally:
            self.stop.set()         # a Feed whose thread has ended is never reused: the next listener makes a new one

    def loop(self):
        wait = 1
        while not self.stop.is_set():
            if time.time() - self.last_used > IDLE_STOP_S and self.listeners == 0:
                break
            try:
                self.read_once(self.url)
                wait = 1
            except Exception as error:
                self.fail("%s" % (error or type(error).__name__))
            if self.stop.is_set():
                break
            if self.non_audio >= MAX_NON_AUDIO:
                self.state = "unsupported"
                break
            if self.state == "playing" or self.non_audio:
                self.drops = [t for t in self.drops if t > time.time() - 86400] + [time.time()]
            self.state = "reconnecting"
            self.stop.wait(wait)
            wait = min(10, wait * 2)                      # reconnect quickly: 1, 2, 4, 8, 10 seconds

    def read_once(self, url, hops=0):
        parts = urlparse(url)
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        conn = stream_connection(parts)
        try:
            conn.request("GET", path, headers={"Icy-MetaData": "1", "User-Agent": USER_AGENT})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader("location") and hops < 5:
                conn.close()
                return self.read_once(redirect_target(url, response.getheader("location")), hops + 1)
            if response.status != 200:
                raise OSError("stream answered %d" % response.status)
            mime = (response.getheader("content-type") or "audio/mpeg").split(";")[0].strip().lower()
            if not mime.startswith("audio/") and mime not in ("application/ogg", "application/octet-stream"):
                # A hotel Wi-Fi login page or a CDN error page: not a reason to give up on the station for good.
                self.non_audio += 1
                raise OSError("answered %s, not audio" % (mime or "nothing"))
            self.non_audio = 0
            self.mime = mime if mime.startswith("audio/") or mime == "application/ogg" else "audio/mpeg"
            try:
                self.kbps = int((response.getheader("icy-br") or "0").split(",")[0])
            except ValueError:
                self.kbps = 0
            try:
                interval = int(response.getheader("icy-metaint") or 0)
            except ValueError:
                interval = 0
            if not 0 < interval <= MAX_META_INTERVAL:
                interval = 0
            self.state, self.connected_at = "playing", time.time()
            self.last_error = ""
            left = interval
            while not self.stop.is_set():
                if time.time() - self.last_used > IDLE_STOP_S and self.listeners == 0:
                    self.stop.set()
                    return
                chunk = response.read(min(8192, left) if interval else 8192)
                if not chunk:
                    raise OSError("stream ended")
                self.add(chunk)
                if interval:
                    left -= len(chunk)
                    if left == 0:
                        length = response.read(1)
                        if not length:
                            raise OSError("stream ended")
                        block = response.read(length[0] * 16) if length[0] else b""
                        match = re.search(rb"StreamTitle='(.*?)';", block, re.S)
                        if match and match.group(1).strip():
                            self.title = match.group(1).decode("utf-8", "replace").strip()
                        left = interval
        finally:
            conn.close()

    def add(self, chunk):
        with self.cond:
            self.data += chunk
            extra = len(self.data) - int(self.rate() * (self.keep_s + 60))
            if extra > 0:
                del self.data[:extra]
                self.start += extra
            self.cond.notify_all()

    def info(self, pos=None):
        hour = time.time() - 3600
        return {"state": self.state, "kbps": self.kbps, "drops_hour": len([t for t in self.drops if t > hour]),
                "depth": round(self.depth(pos if pos is not None else self.end - self.rate() * self.keep_s)),
                "seconds": self.keep_s, "error": self.last_error}


class SmoothServer:
    """The little server on this computer that Pulse's player reads live streams from."""

    def __init__(self):
        self.token = secrets.token_urlsafe(16)
        self.feeds, self.ids, self.lock = {}, {}, threading.Lock()
        self.positions = {}              # station link -> byte position of the newest listener (for the status)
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
        for feed in list(self.feeds.values()):
            feed.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def feed(self, link, seconds):
        with self.lock:
            feed = self.feeds.get(link)
            if feed is None or feed.stop.is_set():
                feed = self.feeds[link] = Feed(link, seconds)
                if link not in self.ids.values():          # one id per station, however often its feed is remade
                    self.ids[secrets.token_hex(8)] = link
            feed.keep_s, feed.last_used = seconds, time.time()
            return feed

    def url(self, link, seconds):
        """The address the player opens for `link`, played `seconds` behind live."""
        self.feed(link, seconds)
        ident = next(k for k, v in self.ids.items() if v == link)
        return "http://127.0.0.1:%d/%s/%s/%d/live" % (self.httpd.server_address[1], self.token, ident, int(seconds))

    def info(self, link):
        feed = self.feeds.get(link)
        if feed is None or feed.stop.is_set():
            return None
        return feed.info(self.positions.get(link))

    def serve(self, handler):
        parts = handler.path.strip("/").split("/")
        if len(parts) != 4 or not hmac.compare_digest(parts[0], self.token) or parts[1] not in self.ids:
            handler.send_error(404)
            return
        link = self.ids[parts[1]]
        seconds = max(5, min(300, int(parts[2]) if parts[2].isdigit() else 20))
        feed = self.feed(link, seconds)
        with feed.cond:
            feed.listeners += 1                   # under the lock: the idle check reads it on another thread
        try:
            # Fill the buffer first (only when the station has just been opened), then start `seconds` behind live.
            with feed.cond:
                deadline = time.time() + seconds + 15
                while feed.end - feed.start < feed.rate() * seconds and time.time() < deadline \
                        and feed.state != "unsupported" and not feed.stop.is_set():
                    feed.cond.wait(1)
                if feed.end == feed.start:
                    handler.send_error(503)
                    return
                pos = max(feed.start, feed.end - int(feed.rate() * seconds))
            handler.send_response(200)
            handler.send_header("Content-Type", feed.mime)
            handler.send_header("Cache-Control", "no-cache, no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            while not feed.stop.is_set():
                with feed.cond:
                    pos = max(pos, feed.start)            # fell behind what is kept: skip ahead
                    if pos >= feed.end:
                        # Everything in memory has gone to the player (which still has some of it to play): wait
                        # for the station, and send the new sound the moment it arrives.
                        until = time.time() + DRY_WAIT_S
                        while pos >= feed.end and time.time() < until and not feed.stop.is_set():
                            feed.cond.wait(0.5)
                        if pos >= feed.end:
                            return                        # the station did not come back: Pulse takes over
                    chunk = bytes(feed.data[pos - feed.start:pos - feed.start + 16384])
                self.positions[link] = pos
                feed.last_used = time.time()
                try:
                    # The player reads as fast as it plays: a blocking write paces us, and the rest stays in memory.
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
                except OSError:
                    return                                # the player stopped or moved on
                pos += len(chunk)
        finally:
            with feed.cond:
                feed.listeners -= 1
            feed.last_used = time.time()
