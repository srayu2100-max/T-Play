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
