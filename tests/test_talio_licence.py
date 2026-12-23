"""The Talio licence in T-Play (owner, 23 Dec 2026: "make all the apps communicate with the licence control").

T-Play reads tplay.lic from the Talio licence folder, checks the owner's signature with Talio's public keys (plain
Python, no internet), shows it in About T-Play, where a licence file can be loaded, and reports this install to the
Talio Licensing Portal. Files are signed here with a test key that the module is told to trust for the test.
"""

import base64
import hashlib
import json
import secrets

import pytest

from tplay import talio_licence as lic

# A test signing key on P-256, made with the module's own curve maths (the module itself only checks).
_N, _G = lic._N, lic._G


def _keypair():
    d = secrets.randbelow(_N - 1) + 1
    q = lic._mul(d, _G)
    b = lambda n: base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()
    return d, {"kty": "EC", "crv": "P-256", "x": b(q[0]), "y": b(q[1])}


def _sign(d, record):
    payload = base64.urlsafe_b64encode(json.dumps(record).encode()).rstrip(b"=").decode()
    e = int.from_bytes(hashlib.sha256(payload.encode()).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r = lic._mul(k, _G)[0] % _N
        s = pow(k, -1, _N) * (e + r * d) % _N
        if r and s:
            break
    sig = base64.urlsafe_b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).rstrip(b"=").decode()
    return json.dumps({"talio_licence": 1, "payload": payload, "sig": sig})


@pytest.fixture
def key(tmp_path, monkeypatch):
    monkeypatch.setenv("TALIO_LICENCE_TEST_DIR", str(tmp_path / "talio"))
    d, jwk = _keypair()
    monkeypatch.setattr(lic, "TALIO_PUBLIC_KEYS", [jwk])
    monkeypatch.setattr(lic.read_licence, "__defaults__", (None, [jwk]))
    return d


def app_licence(**o):
    return {"v": 1, "app": 1, "id": "TAP-2026-000001", "product": "tplay", "customer": "Mekong Coffee", "place": None,
            "count": "device", "devices": 4, "issued": "2026-12-23", "expires": "2099-12-23", "type": "subscription", **o}


def test_reads_a_good_file_and_refuses_the_rest(key):
    good = _sign(key, app_licence())
    assert lic.read_licence(good, "tplay")["state"] == "licensed"
    assert lic.read_licence(good, "time")["state"] == "other_app"
    assert lic.read_licence("", "tplay")["state"] == "none"
    assert lic.read_licence("hello", "tplay")["state"] == "invalid"
    f = json.loads(good)
    f["payload"] = base64.urlsafe_b64encode(json.dumps(app_licence(devices=400)).encode()).rstrip(b"=").decode()
    assert lic.read_licence(json.dumps(f), "tplay")["state"] == "invalid"           # changed by hand
    assert lic.read_licence(_sign(key, app_licence(expires="2020-01-01")), "tplay")["state"] == "ended"
    suite = {"v": 1, "id": "TAL-2026-000001", "customer": "Lotus Hotel", "apps": ["hrm", "tplay"], "issued": "2026-01-01", "expires": None}
    assert lic.read_licence(_sign(key, suite), "tplay")["state"] == "licensed"     # a suite licence that includes T-Play


def test_real_key_rejects_the_sample():
    sample = json.dumps({"talio_licence": 1, "payload": "eyJ2IjoxfQ", "sig": "A" * 86})
    assert lic.read_licence(sample, "tplay")["state"] == "invalid"


def test_save_and_install_number(key):
    assert not lic.save_licence("tplay", "hello")["saved"]
    done = lic.save_licence("tplay", _sign(key, app_licence()))
    assert done["saved"] and lic.current("tplay")["state"] == "licensed"
    first = lic.install_id("tplay")
    assert first == lic.install_id("tplay") and len(first) == 36


def test_reports_the_install(key, monkeypatch):
    lic.save_licence("tplay", _sign(key, app_licence()))
    sent = []
    monkeypatch.setattr(lic, "check_in", lambda body, url=None, timeout=8: (sent.append(body), {"ok": True, "state": "licensed"})[1])
    runner = lic._Runner("tplay", "0.6.2", lambda: "Lobby", None, "")
    runner._stop.set()                       # one round only
    text = runner.recheck()
    lic.check_in({"product": "tplay", "install": runner.status()["install"], "licence": text, "site": "Lobby"})
    assert sent and sent[0]["product"] == "tplay" and "TAP-2026-000001" not in sent[0]["licence"] and sent[0]["licence"].startswith("{")
    assert runner.status()["state"] == "licensed"


def test_about_shows_the_licence_and_loads_a_file(key, tmp_path, monkeypatch, qtbot=None):
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    from tplay.ui import AboutDialog
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dlg = AboutDialog(None)
    state = dlg.findChild(QtWidgets.QLabel, "licenceState")
    assert "No licence file" in state.text()
    f = tmp_path / "tplay.lic"
    f.write_text(_sign(key, app_licence()))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(f), "")))
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok))
    dlg.findChild(QtWidgets.QPushButton, "loadLicence").click()
    assert "Licensed to Mekong Coffee" in state.text()
    dlg.close()
