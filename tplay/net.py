"""Secure (https) connections that work in the packaged app on every system.

A packaged Python app on macOS cannot always find the system's certificate list,
so https lookups would fail. T-Play also carries its own list (certifi) and uses both.
"""

import ssl

_context = None


def ssl_context():
    global _context
    if _context is None:
        # The system's list (which also holds any company network certificates), plus T-Play's own.
        _context = ssl.create_default_context()
        try:
            import certifi
            _context.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
    return _context


def redirect_target(url, location):
    """The address a "Location:" header leads to from `url`: relative links ("/real", "next?x=1") are completed, and
    only http and https are followed (never file:, ftp: and the like). Raises OSError otherwise."""
    from urllib.parse import urljoin, urlparse
    target = urljoin(url, (location or "").strip())
    parts = urlparse(target)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise OSError("the stream redirected to something that is not a web address")
    return target


# ---- Shoutcast "ICY 200 OK" ---------------------------------------------------------------------------------------
# Shoutcast v1 (and v2 in legacy mode) starts its answer with "ICY 200 OK" instead of "HTTP/1.x 200". Python's
# http.client rejects that line (BadStatusLine); FFmpeg accepts it. T-Play's own readers use these classes.

import http.client  # noqa: E402


class IcyResponse(http.client.HTTPResponse):
    def _read_status(self):
        line = str(self.fp.readline(65537), "iso-8859-1")
        if len(line) > 65536:
            raise http.client.LineTooLong("status line")
        if not line:
            raise http.client.RemoteDisconnected("Remote end closed connection without response")
        if line.startswith("ICY "):
            line = "HTTP/1.0 " + line[4:]
        try:
            version, status, *reason = line.split(None, 2)
        except ValueError:
            raise http.client.BadStatusLine(line)
        reason = reason[0].strip() if reason else ""
        if not version.startswith("HTTP/"):
            raise http.client.BadStatusLine(line)
        try:
            code = int(status)
        except ValueError:
            raise http.client.BadStatusLine(line)
        if code < 100 or code > 999:
            raise http.client.BadStatusLine(line)
        return version, code, reason


class IcyHTTPConnection(http.client.HTTPConnection):
    response_class = IcyResponse


class IcyHTTPSConnection(http.client.HTTPSConnection):
    response_class = IcyResponse


def stream_connection(parts, timeout=10):
    """A connection to the host of urlparse() `parts` that also understands Shoutcast's "ICY 200 OK"."""
    if parts.scheme == "https":
        return IcyHTTPSConnection(parts.hostname, parts.port, timeout=timeout, context=ssl_context())
    return IcyHTTPConnection(parts.hostname, parts.port, timeout=timeout)
