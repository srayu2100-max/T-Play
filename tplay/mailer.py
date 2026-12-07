"""Email alerts: a short message to the owner when a zone goes silent or plays again."""

import smtplib
import socket
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import APP_NAME
from .net import ssl_context

SECURITY = ("starttls", "ssl", "none")      # port 587, port 465, plain (only for a server inside the network)


def ready(settings):
    """True when email alerts are on and filled in enough to send."""
    return bool(settings["email_on"] and settings["email_to"].strip() and settings["smtp_host"].strip()
                and settings["smtp_user"].strip())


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
    message["From"] = "%s <%s>" % (APP_NAME, user) if "@" in user else user
    message["To"] = ", ".join(to)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="t-play.local")
    message.set_content(body + "\n\n-- \nSent by %s on %s." % (APP_NAME, socket.gethostname()))
    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl_context())
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
        with server:
            if security == "starttls":
                server.starttls(context=ssl_context())
            if password:
                server.login(user, password)
            server.send_message(message, from_addr=user if "@" in user else to[0], to_addrs=to)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("The email account or app password was not accepted. For Gmail, use an app password "
                           "(Google account → Security → App passwords), not your normal password.")
    except (OSError, smtplib.SMTPException) as error:
        raise RuntimeError("Could not send email: %s" % (error or error.__class__.__name__))
