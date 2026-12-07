"""Read a radio stream's station name and current song (Shoutcast / Icecast "ICY" data)."""

import http.client
import re
from urllib.parse import urlparse

from .net import ssl_context
from .playlist import USER_AGENT

MAX_META_INTERVAL = 256 * 1024


def _decode(raw):
    for encoding in ("utf-8", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def fetch(url, timeout=10):
    """Return {"station": ..., "song": ...} for a stream link; missing parts are left out.

    Opens a separate short connection, reads up to the first song-title block, and closes it.
    """
    parts = urlparse(url)
    if parts.scheme not in ("http", "https"):
        return {}
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=timeout, context=ssl_context())
    else:
        conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Icy-MetaData": "1", "User-Agent": USER_AGENT})
        response = conn.getresponse()
        if response.status != 200:
            return {}
        info = {}
        station = _decode((response.getheader("icy-name") or "").encode("latin-1", "replace")).strip()
        if station:
            info["station"] = station
        try:
            interval = int(response.getheader("icy-metaint") or 0)
        except ValueError:
            interval = 0
        if 0 < interval <= MAX_META_INTERVAL:
            audio = response.read(interval)
            length_byte = response.read(1)
            if len(audio) == interval and length_byte:
                block = response.read(length_byte[0] * 16)
                match = re.search(r"StreamTitle='(.*?)';", _decode(block.rstrip(b"\0")), re.S)
                if match and match.group(1).strip():
                    info["song"] = match.group(1).strip()
        return info
    except (OSError, http.client.HTTPException):
        return {}
    finally:
        conn.close()
