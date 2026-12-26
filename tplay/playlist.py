"""Tracks and playlist loading: files, folders, URLs, M3U/PLS/XSPF playlists."""

import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlparse

PLAYLIST_EXT = {".m3u", ".m3u8", ".pls", ".xspf"}
MEDIA_EXT = {
    # audio
    ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".oga", ".opus", ".wma",
    ".aiff", ".aif", ".ape", ".ac3", ".dts", ".mka", ".alac", ".mid", ".midi",
    # video (the sound plays)
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".mpg", ".mpeg", ".wmv", ".m4v", ".ts",
}
MAX_PLAYLIST_BYTES = 2 * 1024 * 1024
USER_AGENT = "T-Play/0.1"     # unchanged on purpose: stations may know players by this name


@dataclass
class Track:
    source: str          # file path or URL
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0  # filled in once the song has played

    def __post_init__(self):
        if not self.title:
            self.title = title_from(self.source)


STREAM_SCHEMES = ("http", "https", "rtsp", "rtsps", "mms", "mmsh", "rtmp", "udp", "rtp", "srt")
UDP_TIMEOUT_US = 10 * 1000 * 1000   # a UDP source silent this long counts as dropped (then Pulse reconnects)


def is_url(source):
    return urlparse(source).scheme in STREAM_SCHEMES


def _host_port(netloc):
    """Split "@239.1.1.1:1234", "@:1234" or "0.0.0.0:1234" (VLC writes an "@" before the group)."""
    host, _, port = netloc.split("@")[-1].rpartition(":")
    return host, port


def network_link(protocol, multicast, port, address=""):
    """The VLC-style link for a UDP or RTP stream, e.g. udp://@:1234 or rtp://@239.1.1.1:5004."""
    return "%s://@%s:%d" % (protocol.lower(), address.strip() if multicast else "", int(port))


def engine_url(source, platform=None):
    """Rewrite VLC-style UDP / RTP links into the form Pulse's engine opens; other links are unchanged."""
    import sys
    platform = platform or sys.platform
    parts = urlparse(source)
    if parts.scheme not in ("udp", "rtp"):
        return source
    host, port = _host_port(parts.netloc)
    options = parts.query
    if parts.scheme == "udp":
        # The receive buffer (fifo_size) needs a threading feature the engine's Windows build lacks,
        # and asking for it there makes the link fail to open; the timeout works everywhere.
        extra = "timeout=%d" % UDP_TIMEOUT_US
        if not platform.startswith("win"):
            extra = "overrun_nonfatal=1&fifo_size=1000000&" + extra
        options = options + "&" + extra if options else extra
    return "%s://%s:%s%s" % (parts.scheme, host or "0.0.0.0", port, "?" + options if options else "")


def ext_of(source):
    path = urlparse(source).path if is_url(source) else source
    return os.path.splitext(path)[1].lower()


def title_from(source):
    parts = urlparse(source)
    if parts.scheme in ("udp", "rtp"):
        host, port = _host_port(parts.netloc)
        name = parts.scheme.upper()
        if host and host != "0.0.0.0":
            return "%s multicast %s:%s" % (name, host, port) if _is_multicast(host) else "%s stream %s:%s" % (
                name, host, port)
        return "%s stream · port %s" % (name, port)
    path = parts.path if is_url(source) else source
    name = unquote(os.path.basename(path.rstrip("/\\")))
    stem = os.path.splitext(name)[0]
    return stem or source


def _is_multicast(host):
    import ipaddress
    try:
        return ipaddress.ip_address(host).is_multicast
    except ValueError:
        return False


def is_downloadable(track):
    """True for a link to a media file, which can be saved for offline play.
    Live streams have no file to save."""
    scheme = urlparse(track.source).scheme
    return scheme in ("http", "https") and ext_of(track.source) in MEDIA_EXT


def resolve(base, ref):
    """Turn a playlist entry into a full path or URL. None when a playlist loaded from a web link points
    somewhere it may not: a list from the internet can only name web links (http, https), or entries
    relative to its own address - never this computer's files, a drive letter or a network share."""
    if is_url(base):
        # "/etc/passwd" on a web list means that address on the list's own web server, never a file here.
        if ref.startswith("\\") or re.match(r"[A-Za-z]:[\\/]", ref):        # \\host\share, C:\Users\...
            return None
        joined = urljoin(base, ref)
        return joined if urlparse(joined).scheme in ("http", "https") else None
    if is_url(ref) or os.path.isabs(ref):
        return ref
    return os.path.normpath(os.path.join(os.path.dirname(base), ref))


def parse_m3u(text, base):
    tracks, title, artist = [], "", ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("﻿")
        if not line:
            continue
        if line.upper().startswith("#EXTINF:"):
            info = line.split(",", 1)[1].strip() if "," in line else ""
            if " - " in info:
                artist, title = [p.strip() for p in info.split(" - ", 1)]
            else:
                artist, title = "", info
            continue
        if line.startswith("#"):
            continue
        target = resolve(base, line)
        if target:
            tracks.append(Track(target, title, artist))
        title, artist = "", ""
    return tracks


def parse_pls(text, base):
    files, titles = {}, {}
    for raw in text.splitlines():
        if "=" not in raw:
            continue
        key, value = [p.strip() for p in raw.split("=", 1)]
        low = key.lower()
        if low.startswith("file") and low[4:].isdigit():
            files[int(low[4:])] = value
        elif low.startswith("title") and low[5:].isdigit():
            titles[int(low[5:])] = value
    return [Track(target, titles.get(n, "")) for n in sorted(files) if files[n]
            for target in [resolve(base, files[n])] if target]


def parse_xspf(text, base):
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("This playlist uses XML features Pulse does not accept.")
    root = ET.fromstring(text)
    tracks = []
    for node in root.iter():
        if not node.tag.endswith("}track") and node.tag != "track":
            continue
        fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in node}
        location = fields.get("location", "")
        if not location:
            continue
        if location.startswith("file://"):
            if is_url(base):
                continue                      # a list from the internet may not point at files on this computer
            location = unquote(urlparse(location).path)
        target = resolve(base, location)
        if target:
            tracks.append(Track(target, fields.get("title", ""), fields.get("creator", ""), fields.get("album", "")))
    return tracks


def parse_playlist(text, base):
    ext = ext_of(base)
    if ext == ".pls":
        return parse_pls(text, base)
    if ext == ".xspf":
        return parse_xspf(text, base)
    if "#EXT-X-" in text:
        # An HLS stream manifest, not a list of songs: play it as one stream.
        return [Track(base)]
    return parse_m3u(text, base)


def fetch_text(url):
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Playlists can only be loaded from http or https links.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    from .net import ssl_context
    with urllib.request.urlopen(request, timeout=15, context=ssl_context()) as response:
        data = response.read(MAX_PLAYLIST_BYTES + 1)
    if len(data) > MAX_PLAYLIST_BYTES:
        raise ValueError("This playlist is too large.")
    return data.decode("utf-8", errors="replace")


def scan_folder(folder):
    found = []
    for directory, subdirs, names in os.walk(folder):
        subdirs.sort()
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in MEDIA_EXT:
                found.append(Track(os.path.join(directory, name)))
    return found


def load_source(source, fetch=fetch_text):
    """Return the tracks for a file, folder, link or playlist."""
    source = source.strip()
    if not source:
        raise ValueError("Nothing to add.")
    if is_url(source):
        if ext_of(source) in PLAYLIST_EXT:
            return parse_playlist(fetch(source), source)
        return [Track(source)]
    if os.path.isdir(source):
        return scan_folder(source)
    if os.path.isfile(source):
        if ext_of(source) in PLAYLIST_EXT:
            with open(source, encoding="utf-8", errors="replace") as f:
                return parse_playlist(f.read(MAX_PLAYLIST_BYTES), source)
        return [Track(source)]
    raise ValueError("Not a file, folder or link: " + source)
