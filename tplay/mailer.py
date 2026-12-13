"""Email alerts: a short message to the owner when a zone goes silent or plays again."""

import smtplib
import socket
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import APP_NAME
from .net import ssl_context

SECURITY = ("starttls", "ssl", "none")      # port 587, port 465, plain (only for a server inside the network)

# Ready-made mail services: name -> (label, server, port, security, user name, from address, password hint).
# The password or token itself is never stored here: it is typed into Settings on each computer.
PROVIDERS = {
    "talio": ("Talio Enterprise Suite", "smtp.mx.cloudflare.net", 465, "ssl", "api_token",
              "noreply@talioenterprisesuite.cloud", "The Talio API token"),
    "gmail": ("Gmail", "smtp.gmail.com", 587, "starttls", "", "",
              "An app password: Google account → Security → 2-Step Verification → App passwords"),
    "outlook": ("Outlook / Microsoft 365", "smtp.office365.com", 587, "starttls", "", "",
                "The account's password (or app password)"),
    "other": ("Other mail server", "", 587, "starttls", "", "", "The password for that account"),
}


def ready(settings):
    """True when email alerts are on and filled in enough to send."""
    return bool(settings["email_on"] and settings["email_to"].strip() and settings["smtp_host"].strip()
                and (settings["smtp_user"].strip() or settings["smtp_from"].strip()))


def sender(settings):
    """The address alerts come from: the From address, or the user name when that is an address."""
    try:
        sent_from = str(settings["smtp_from"]).strip()
    except KeyError:
        sent_from = ""
    user = settings["smtp_user"].strip()
    return sent_from or (user if "@" in user else "")


def one_line(text, limit=200):
    """text on one line: line breaks and other control characters become a space (a zone name sent over the network
    must never break an email header, or the alert for that zone would not be sent)."""
    import re
    if text is None:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", str(text))).strip()[:limit]


def recipients(text):
    return [part.strip() for part in text.replace(";", ",").split(",") if "@" in part]


def send(settings, subject, body, timeout=20):
    """Send one email with the settings' account. Raises with a plain reason when it fails."""
    to = recipients(settings["email_to"])
    if not to:
        raise ValueError("Type the email address that should get the alerts.")
    host, port = settings["smtp_host"].strip(), int(settings["smtp_port"])
    user, password = settings["smtp_user"].strip(), settings["smtp_password"]
    security = settings["smtp_security"] if settings["smtp_security"] in SECURITY else "starttls"
    message = EmailMessage()
    from_address = sender(settings)
    if not from_address:
        raise ValueError("Type the address the alerts should come from.")
    message["From"] = "%s <%s>" % (APP_NAME, from_address)
    message["To"] = ", ".join(to)
    message["Subject"] = one_line(subject)
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="t-play.local")
    message.set_content(body + "\n\n-- \nSent by %s on %s." % (APP_NAME, socket.gethostname()))
    try:
        # local_hostname: without it Python looks up this computer's full network name first, which can
        # take half a minute on some networks.
        if security == "ssl":
            server = smtplib.SMTP_SSL(host, port, local_hostname="t-play", timeout=timeout, context=ssl_context())
        else:
            server = smtplib.SMTP(host, port, local_hostname="t-play", timeout=timeout)
        with server:
            if security == "starttls":
                server.starttls(context=ssl_context())
            if password:
                server.login(user, password)
            server.send_message(message, from_addr=from_address, to_addrs=to)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("The mail server did not accept the user name or password. For Talio, use the API "
                           "token; for Gmail, an app password (Google account → Security → App passwords), not "
                           "your normal password.")
    except (OSError, smtplib.SMTPException) as error:
        raise RuntimeError("Could not send email: %s" % (error or error.__class__.__name__))
