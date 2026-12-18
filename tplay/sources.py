"""Where music may come from when the request does not come from someone sitting at this computer.

Talio (settings and commands), the zone controller's network key and the phone remote's manager PIN can all
tell T-Play to play "a source". A source such as \\\\attacker\\share\\a.mp3 makes a Windows PC open a network
share and hand the signed-in user's password hash to that computer; "file:" and "tplay-backup:" read local
files; "ftp:", "tcp:" and others go straight to FFmpeg's protocol handlers; "http://192.168.x.x/" sends requests
into the venue network. One check, here, is used for every such origin:

    * links: http, https, udp and rtp only (a link to this network's own addresses only if it is already in this
      computer's settings, or this computer's owner allows it: Settings "allow_private_streams");
    * folders and files: only inside a folder this computer's own settings already use (a playlist's folder, the
      fallback folder, the folder of an announcement) - never one a remote origin names for the first time;
    * never: UNC paths (\\\\host\\share, //host/share, \\\\?\\...), file:, tplay-backup:, ".." in a path.

A source that is already in this computer's settings exactly (set up here by the owner) stays allowed when
Talio sends it back unchanged, so editing a playlist in Talio never drops what was added on this computer.
A source that is only a name (a saved playlist) is not checked here.

DNS names are not resolved: a host name that points to a private address is not caught (a name is not the
same as the address it has this minute).
"""

import ipaddress
import os
import re
import socket
from urllib.parse import urlparse

REMOTE_SCHEMES = ("http", "https", "udp", "rtp")
# What the app's own "add a link" boxes accept (playlist.STREAM_SCHEMES): kept when already set up on this computer.
LOCAL_SCHEMES = ("http", "https", "rtsp", "rtsps", "mms", "mmsh", "rtmp", "udp", "rtp", "srt")
NEVER_SCHEMES = ("file", "tplay-backup")
MAX_SOURCE_LENGTH = 2000
BLOCKED_NAMES = ("localhost", "metadata.google.internal")


class SourceRefused(ValueError):
    """This source may not be played from a remote origin."""


def _scheme(text):
    """The URL scheme of text, or "" for a plain path ("C:\\x" has a drive letter, not a scheme)."""
    match = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):", text)
    if not match or len(match.group(1)) == 1:
        return ""
    return match.group(1).lower()


def is_network_path(text):
    """\\\\host\\share, //host/share, \\\\?\\C:\\x, \\\\.\\device."""
    return text.startswith(("\\\\", "//", "\\/", "/\\"))


def _has_parent_step(text):
    return ".." in re.split(r"[\\/]", text)


def _address(host):
    """The ip address a host text stands for ("2130706433" and "0x7f.1" count as addresses), or None."""
    host = host.strip("[]")
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fA-FxX.]+", host) and re.search(r"\d", host):
        try:
            return ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
            return None
    return None


def is_private_host(host):
    """True for this computer, the local network and other addresses that are not on the public internet."""
    host = (host or "").lower().rstrip(".")
    if host in BLOCKED_NAMES or host.endswith(".localhost") or host.endswith(".internal"):
        return True
    address = _address(host)
    if address is None:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return (address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified or
            address.is_reserved or address.is_multicast)


def _norm(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def inside(path, root):
    """True when path is root or lies inside it (symbolic links are followed, case ignored where the disk does)."""
    try:
        path, root = _norm(path), _norm(root)
        return os.path.commonpath([path, root]) == root
    except ValueError:                      # different drives
        return False


class SourcePolicy:
    """What a remote origin may make this computer play. roots: folders it may use; known: sources that are
    already set up here; strict=False (a settings file the owner chose to import) allows any local path."""

    def __init__(self, roots=(), known=(), allow_private=False, strict=True):
        self.roots = [r for r in roots if isinstance(r, str) and r]
        self.known = set(known)
        self.allow_private = allow_private
        self.strict = strict

    @classmethod
    def for_settings(cls, settings):
        """The policy for what Talio and network controllers send to this computer."""
        roots, known = set(), set()

        def note(source, folder=False):
            if not isinstance(source, str) or not source.strip():
                return
            source = source.strip()
            known.add(source)
            if _scheme(source) or is_network_path(source):
                return
            roots.add(source if folder else os.path.dirname(source))

        note(settings["fallback_folder"], folder=True)
        for track in settings["queue"]:
            note(track.get("source") if isinstance(track, dict) else None)
        for tracks in settings["playlists"].values():
            for track in tracks if isinstance(tracks, list) else []:
                note(track.get("source") if isinstance(track, dict) else None)
        for item in settings["schedule"]:
            if isinstance(item, dict):
                if item.get("kind") == "folder":
                    note(item.get("source"), folder=True)
                elif item.get("kind") == "stream":
                    note(item.get("source"))
        for item in settings["announcements"]:
            note(item.get("source") if isinstance(item, dict) else None)
        for link in (settings["stream_low_links"] or {}).items():
            for text in link:
                note(text)
        roots.discard("")
        return cls(roots, known, bool(settings["allow_private_streams"]))

    @classmethod
    def for_import(cls):
        """A settings file the owner chose: links and local paths, but never what could leak a password."""
        return cls(strict=False)

    def refusal(self, source):
        """Why source may not be played from a remote origin, or "" when it may."""
        if not isinstance(source, str):
            return "not text"
        text = source.strip()
        if not text:
            return "empty"
        if len(text) > MAX_SOURCE_LENGTH or re.search(r"[\x00-\x1f\x7f]", text):
            return "not a usable link or path"
        scheme = _scheme(text)
        if scheme in NEVER_SCHEMES:
            return "%s: sources are not allowed" % scheme
        if text.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
            return "device paths are not allowed"
        if scheme:
            if scheme in REMOTE_SCHEMES or (text in self.known and scheme in LOCAL_SCHEMES):
                return self._link_refusal(text, scheme)
            return "%s: links are not allowed" % scheme
        if is_network_path(text):
            if self.strict and text in self.known:
                return ""                              # a share the owner chose on this computer
            return "network shares are not allowed"
        if _has_parent_step(text):
            return "paths with .. are not allowed"
        if not self.strict:
            return ""
        if text in self.known:
            return ""
        if not os.path.isabs(text):
            return "not a full path"
        if not any(inside(text, root) for root in self.roots):
            return "not inside a folder this computer already uses for music"
        return ""

    def _link_refusal(self, text, scheme):
        if scheme in ("udp", "rtp"):
            return ""                                  # listens on this computer's own network card
        try:
            host = urlparse(text).hostname
        except ValueError:
            return "not a valid link"
        if not host:
            return "no address in the link"
        if "%" in host or "\\" in text:
            return "the address is written in a way T-Play does not accept"    # %31%32%37.0.0.1 is 127.0.0.1 to Qt
        try:
            host = host.encode("idna").decode("ascii")             # a name in its own script: check what it really is
        except UnicodeError:
            return "the address is written in a way T-Play does not accept"
        if is_private_host(host) and not self.allow_private and text not in self.known:
            return "addresses on this computer's own network are not allowed"
        return ""

    @staticmethod
    def normalise(source):
        """source with an internationalised host name written in punycode (what the player will look up)."""
        if not isinstance(source, str):
            return source
        text = source.strip()
        parts = urlparse(text) if _scheme(text) in ("http", "https") else None
        try:
            host = parts.hostname if parts else None
            if not host or host.isascii():
                return text
            ascii_host = host.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            return text
        return text.replace(host, ascii_host, 1) if host in text else text.replace(host.upper(), ascii_host, 1)

    def ok(self, source):
        return not self.refusal(source)

    def check(self, source, what="source"):
        """source (stripped) when it may be played; else raises SourceRefused with a plain reason."""
        reason = self.refusal(source)
        if reason:
            raise SourceRefused("This %s is not allowed from a remote control: %s." % (what, reason))
        return self.normalise(source)


def filter_config(values, policy, previous=None):
    """values (settings from Talio or a file) without the sources the policy refuses: (new values, what was left out).

    previous: this computer's settings now. A refused item is not simply lost: an item with the same id that is
    already here stays as it was, a playlist that would end up empty keeps its songs, and a schedule or announcement
    list that would end up empty because of refusals is left as it is. (A set-up that cannot be used must never turn
    into silence.) What happened is in the list that is returned, so it can be shown."""
    out, refused = dict(values), []
    previous = previous or {}

    def fix(item):
        """item with its source in punycode form."""
        if isinstance(item, dict) and isinstance(item.get("source"), str):
            return dict(item, source=policy.normalise(item["source"]))
        return item

    def keep(source, what):
        reason = policy.refusal(source)
        if reason:
            refused.append("%s %s (%s)" % (what, str(source)[:80], reason))
        return not reason

    def earlier(key, ident):
        return next((i for i in previous.get(key) or [] if isinstance(i, dict) and ident is not None
                     and i.get("id") == ident), None)

    if isinstance(out.get("playlists"), dict):
        lists = {}
        for name, tracks in out["playlists"].items():
            if isinstance(tracks, list):
                lists[name] = [fix(t) for t in tracks if isinstance(t, dict) and t.get("source") and
                               keep(t.get("source"), "song")]
                if not lists[name] and tracks and isinstance((previous.get("playlists") or {}).get(name), list):
                    lists[name] = previous["playlists"][name]
                    refused.append("playlist %s: kept the songs it had" % name)
        out["playlists"] = lists
    for key, kinds, what in (("schedule", ("stream", "folder"), "schedule item"), ("announcements", None, "announcement")):
        if not isinstance(out.get(key), list):
            continue
        items = []
        for item in out[key]:
            if isinstance(item, dict) and (kinds is None or item.get("kind") in kinds) and \
                    not keep(item.get("source"), what):
                old = earlier(key, item.get("id"))
                if old is not None:
                    items.append(old)
                    refused.append("%s %s: kept the one it had" % (what, item.get("name") or item.get("id")))
                continue
            items.append(fix(item))
        if not items and out[key] and previous.get(key):
            items = list(previous[key])
            refused.append("every %s was refused: kept the ones it had" % what)
        out[key] = items
    if isinstance(out.get("queue"), list):
        out["queue"] = [fix(t) for t in out["queue"] if isinstance(t, dict) and t.get("source") and
                        keep(t.get("source"), "song")]
    if "fallback_folder" in out and out["fallback_folder"] and not keep(out["fallback_folder"], "fallback folder"):
        del out["fallback_folder"]
    if isinstance(out.get("stream_low_links"), dict):
        out["stream_low_links"] = {k: v for k, v in out["stream_low_links"].items()
                                  if keep(k, "stream") and keep(v, "low-data link")}
    return out, refused


EMERGENCY_EXTENSIONS = ("mp3", "m4a", "aac", "wav", "ogg", "opus", "flac")


def emergency_file_ok(path, folder):
    """True only for a regular file that lies inside the emergency folder and has an audio extension: no "..", and
    no link that leads out of the folder. This is all the emergency player will play (besides the generated chime,
    which is also a file in that folder)."""
    if not isinstance(path, str) or not isinstance(folder, str) or not path or not folder:
        return False
    if re.search(r"[\x00-\x1f\x7f]", path) or _scheme(path) or is_network_path(path) or _has_parent_step(path):
        return False
    if os.path.splitext(path)[1].lower().lstrip(".") not in EMERGENCY_EXTENSIONS:
        return False
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return False
    except OSError:
        return False
    return inside(path, folder) and _norm(os.path.dirname(path)) == _norm(folder)
