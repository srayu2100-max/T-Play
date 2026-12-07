"""Serve a pretend GitHub release of one file, for testing T-Play's updater in the build.

    python packaging/fake_release.py T-Play-Linux.tar.gz 8765

Writes release.json next to the file and serves that folder on 127.0.0.1:<port>.
"""
import functools
import hashlib
import http.server
import json
import os
import sys

path, port = os.path.abspath(sys.argv[1]), int(sys.argv[2])
folder, name = os.path.split(path)
data = open(path, "rb").read()
feed = {"tag_name": "v99.0.0", "draft": False, "prerelease": False, "html_url": "http://127.0.0.1:%d/" % port,
        "assets": [{"name": name, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                    "browser_download_url": "http://127.0.0.1:%d/%s" % (port, name)}]}
with open(os.path.join(folder, "release.json"), "w") as f:
    json.dump(feed, f)
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)
http.server.ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()
