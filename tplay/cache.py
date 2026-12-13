"""Offline cache: songs are downloaded fully to disk and played from there."""

import hashlib
import os
import re
import queue
import shutil
import threading
import urllib.request
from urllib.parse import urlparse

from .net import ssl_context
from .playlist import USER_AGENT, ext_of


MAX_SONG_BYTES = 500 * 1024 * 1024      # one download never grows past this (a link that never ends is not a song)
FREE_RESERVE_BYTES = 300 * 1024 * 1024  # and never takes the disk below this much free space
AUDIO_TYPES = ("application/ogg", "application/x-ogg", "application/octet-stream", "binary/octet-stream",
               "application/mp4", "application/mpeg")


class TooBig(OSError):
    """The download passed its size limit (or the disk's free-space reserve)."""


class Cache:
    def __init__(self, directory, limit_bytes):
        self.directory = directory
        self.limit_bytes = limit_bytes
        os.makedirs(directory, exist_ok=True)

    def path_for(self, url):
        name = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return os.path.join(self.directory, name + ext_of(url))

    def has(self, url):
        return os.path.isfile(self.path_for(url))

    def touch(self, url):
        """Mark a song as recently played so it is kept longest."""
        try:
            os.utime(self.path_for(url))
        except OSError:
            pass

    def _files(self):
        out = []
        for name in os.listdir(self.directory):
            path = os.path.join(self.directory, name)
            if os.path.isfile(path) and not name.endswith(".part"):
                stat = os.stat(path)
                out.append((stat.st_mtime, stat.st_size, path))
        return sorted(out)

    def size(self):
        return sum(size for _, size, _ in self._files())

    def enforce_limit(self, keep=()):
        """Delete the least recently played songs until the cache fits."""
        files = self._files()
        total = sum(size for _, size, _ in files)
        keep = set(keep)
        for _, size, path in files:
            if total <= self.limit_bytes:
                break
            if path in keep:
                continue
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass

    def song_limit(self):
        return min(self.limit_bytes, MAX_SONG_BYTES)

    def _check_room(self, extra=0):
        try:
            free = shutil.disk_usage(self.directory).free
        except OSError:
            return
        if free - extra < FREE_RESERVE_BYTES:
            raise TooBig("Not enough free disk space to save this song.")

    def download(self, url, progress=None, timeout=30):
        """Download url into the cache and return its local path.

        Stops (and leaves no file, the .part included) when the answer is not sound or video, is bigger than the
        cache limit or 500 MB, or would take the disk below its free-space reserve: a link that is really an
        endless stream or a huge file must not fill the disk."""
        path = self.path_for(url)
        if os.path.isfile(path):
            return path
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("Only http and https links can be saved.")
        part = path + ".part"
        cap = self.song_limit()
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=ssl_context()) as response:
                if urlparse(response.geturl()).scheme not in ("http", "https"):
                    raise ValueError("The link was redirected to something that is not a web address.")
                kind = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if kind and not (kind.startswith(("audio/", "video/")) or kind in AUDIO_TYPES):
                    raise ValueError("The link is not a song (it answered %s)." % kind)
                total = int(response.headers.get("Content-Length") or 0)
                if total > cap:
                    raise TooBig("The song is bigger than the %d MB limit for one download." % (cap // 1024 // 1024))
                self._check_room(total)
                with open(part, "wb") as out:
                    done = 0
                    while True:
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        if done > cap:
                            raise TooBig("The download passed the %d MB limit for one song." % (cap // 1024 // 1024))
                        if done % (8 * 1024 * 1024) < 64 * 1024:
                            self._check_room()
                        if progress and total:
                            progress(min(100, done * 100 // total))
                    if total and done < total:
                        raise OSError("Download stopped early.")
            os.replace(part, path)
        except BaseException:
            try:
                os.remove(part)
            except OSError:
                pass
            raise
        self.enforce_limit(keep=[path])
        return path


class Downloader:
    """Downloads songs one at a time on a background thread."""

    def __init__(self, cache, on_progress=None, on_done=None):
        self.cache = cache
        self.on_progress = on_progress
        self.on_done = on_done
        self.pending = set()
        self.last_error = ""         # why the last download failed (also written to the log, once per reason)
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, url):
        with self._lock:
            if url in self.pending or self.cache.has(url):
                return False
            self.pending.add(url)
        self._queue.put(url)
        return True

    def _run(self):
        while True:
            url = self._queue.get()
            ok = True
            try:
                report = (lambda pct, u=url: self.on_progress(u, pct)) if self.on_progress else None
                self.cache.download(url, report)
            except Exception as error:
                ok = False
                reason = "%s: %s" % (type(error).__name__, error)
                if reason != self.last_error:
                    self.last_error = reason
                    from . import applog
                    applog.write("Download failed (%s): %s" % (re.sub(r"[?#].*", "", url), reason))
            with self._lock:
                self.pending.discard(url)
            if self.on_done:
                self.on_done(url, ok)
