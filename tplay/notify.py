"""Alerts by LINE and Telegram (as well as e-mail, see mailer.py).

LINE: a LINE Official Account with the Messaging API (LINE Notify closed in 2025). T-Play needs its channel
access token and the user, group or room ID to send to. Telegram: a bot from @BotFather (its token) and
the chat or group ID.
"""

import json
import os
import urllib.error
import urllib.request

from .net import ssl_context

TELEGRAM_API = os.environ.get("TPLAY_TELEGRAM_API", "https://api.telegram.org")
LINE_API = os.environ.get("TPLAY_LINE_API", "https://api.line.me")


def _post(url, body, headers=None, timeout=15):
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    handlers = [urllib.request.HTTPSHandler(context=ssl_context())]
    if url.startswith(("http://127.0.0.1", "http://localhost")):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            return json.loads(response.read(1024 * 1024).decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise PermissionError("the token was not accepted")
        if error.code in (400, 404):
            raise ValueError("the chat or recipient ID was not found (%d)" % error.code)
        raise RuntimeError("the service answered %d" % error.code)
    except (OSError, ValueError) as error:
        raise RuntimeError("could not reach the service: %s" % (getattr(error, "reason", None) or error))


def telegram(token, chat, text):
    if not token.strip() or not str(chat).strip():
        raise ValueError("type the bot token and the chat ID")
    _post("%s/bot%s/sendMessage" % (TELEGRAM_API, token.strip()),
          {"chat_id": str(chat).strip(), "text": text[:4000], "disable_web_page_preview": True})


def line(token, to, text):
    if not token.strip() or not to.strip():
        raise ValueError("type the channel access token and the ID to send to")
    _post(LINE_API + "/v2/bot/message/push", {"to": to.strip(), "messages": [{"type": "text", "text": text[:4900]}]},
          headers={"Authorization": "Bearer %s" % token.strip()})


def channels(settings):
    """The chat channels that are on and filled in."""
    found = []
    if settings["telegram_on"] and settings["telegram_token"].strip() and settings["telegram_chat"].strip():
        found.append("Telegram")
    if settings["line_on"] and settings["line_token"].strip() and settings["line_to"].strip():
        found.append("LINE")
    return found


def send(settings, subject, body, include_email=True):
    """Send to every channel that is on (Telegram, LINE and, if ready, e-mail).
    Returns [(channel, error)] for the ones that failed (empty when all went out)."""
    from . import mailer
    text = "%s\n\n%s" % (subject, body)
    failed = []
    for name, send_one in (("Telegram", lambda: telegram(settings["telegram_token"], settings["telegram_chat"], text)),
                           ("LINE", lambda: line(settings["line_token"], settings["line_to"], text))):
        if name in channels(settings):
            try:
                send_one()
            except Exception as error:
                failed.append((name, str(error)))
    if include_email and mailer.ready(settings):
        try:
            mailer.send(settings, subject, body)
        except Exception as error:
            failed.append(("E-mail", str(error)))
    return failed


def anything_on(settings):
    from . import mailer
    return bool(channels(settings)) or mailer.ready(settings)
