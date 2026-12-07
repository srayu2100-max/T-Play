"""Email alerts, sent to a small pretend mail server on this computer."""

import socketserver
import threading

import pytest

from tplay import mailer


class FakeSMTP(socketserver.StreamRequestHandler):
    received = []
    password = "app-pass"

    def say(self, line):
        self.wfile.write((line + "\r\n").encode())

    def handle(self):
        self.say("220 fake")
        message = None
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode().rstrip("\r\n")
            word = line.split(" ")[0].upper()
            if message is not None:
                if line == ".":
                    self.received.append("\n".join(message))
                    message = None
                    self.say("250 ok")
                else:
                    message.append(line)
            elif word in ("EHLO", "HELO"):
                self.wfile.write(b"250-fake\r\n250 AUTH PLAIN LOGIN\r\n")
            elif word == "AUTH":
                import base64
                secret = base64.b64decode(line.split(" ")[2]).split(b"\0")[-1].decode()
                self.say("235 ok" if secret == self.password else "535 bad credentials")
            elif word == "DATA":
                message = []
                self.say("354 go")
            elif word == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


@pytest.fixture
def server():
    FakeSMTP.received = []
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeSMTP)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def values(port, **changes):
    data = {"email_on": True, "email_to": "owner@example.com, manager@example.com", "smtp_host": "127.0.0.1",
            "smtp_port": port, "smtp_security": "none", "smtp_user": "alerts@example.com",
            "smtp_password": "app-pass", "smtp_from": ""}
    data.update(changes)
    return data


def test_alert_email_is_sent(server):
    mailer.send(values(server), "T-Play: Spa needs attention", "Spa is not connected.")
    assert len(FakeSMTP.received) == 1
    mail = FakeSMTP.received[0]
    assert "Subject: T-Play: Spa needs attention" in mail and "Spa is not connected." in mail
    assert "owner@example.com, manager@example.com" in mail


def test_wrong_password_is_explained(server):
    with pytest.raises(RuntimeError, match="app password"):
        mailer.send(values(server, smtp_password="wrong"), "x", "y")


def test_unreachable_server_and_missing_address(server):
    with pytest.raises(RuntimeError, match="Could not send"):
        mailer.send(values(1, smtp_host="127.0.0.1"), "x", "y", timeout=3)
    with pytest.raises(ValueError):
        mailer.send(values(server, email_to="nobody"), "x", "y")


def test_ready_and_recipients():
    assert mailer.recipients("a@x.com; b@y.com, junk") == ["a@x.com", "b@y.com"]
    assert mailer.ready(values(25)) and not mailer.ready(values(25, email_on=False))
    assert not mailer.ready(values(25, smtp_user=""))


def test_talio_sends_from_its_own_address(server):
    mailer.send(values(server, smtp_user="api_token", smtp_from="noreply@talioenterprisesuite.cloud"), "x", "y")
    assert "From: T-Play <noreply@talioenterprisesuite.cloud>" in FakeSMTP.received[0]
    assert mailer.PROVIDERS["talio"][1:6] == ("smtp.mx.cloudflare.net", 465, "ssl", "api_token",
                                              "noreply@talioenterprisesuite.cloud")


def test_talio_is_the_default(tmp_path):
    from tplay.settings import Settings
    settings = Settings(str(tmp_path))
    assert settings["email_provider"] == "talio" and settings["smtp_host"] == "smtp.mx.cloudflare.net"
    assert settings["smtp_port"] == 465 and settings["smtp_security"] == "ssl" and settings["smtp_user"] == "api_token"
