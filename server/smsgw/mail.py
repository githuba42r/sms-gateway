"""Outgoing email: ``Mailer`` Protocol, SMTP + fake implementations, effective SMTP configuration and the
outbox-backed ``MailService``.

Sending never happens inside a web request: ``MailService.send`` encrypts the message into the ``outbox`` table
and the scheduler's ``send_outbox`` step delivers it (3 attempts, back-off 60 s then 300 s). Message bodies
carry one-time links, so they are never logged and are stored envelope-encrypted; only exception *types* are
logged.

Configuration comes from env (``SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_SECURITY``) and
from the admin page (settings key ``smtp_config``). When the settings row exists it overrides env as a whole;
its password is envelope-encrypted (aad ``smtp_password``) and never returned by any API.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Callable, Optional, Protocol

log = logging.getLogger(__name__)

SETTING_KEY = "smtp_config"
PASSWORD_AAD = b"smtp_password"
OUTBOX_AAD = b"outbox"
SECURITIES = ("starttls", "ssl", "none")
DEFAULT_PORTS = {"starttls": 587, "ssl": 465, "none": 25}
SMTP_TIMEOUT_S = 10
SEND_DEADLINE_S = 15                # hard wall-clock limit for one outbox send (the socket is shut down after it)
CONNECT_TIMEOUT_S = 5               # socket timeout for connect, banner and TLS handshake of one send (the deadline watchdog cannot abort these)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_ATTEMPTS = 3
BACKOFF_S = (60, 300)
CLAIM_S = 120                      # a claimed row that never finishes (crash) is retried after this
_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$")


def normalise_email(value: object) -> str:
    """Lower-cased, trimmed address; ValueError if it is not a plain ``local@domain.tld`` (no names, no CR/LF)."""
    if not isinstance(value, str):
        raise ValueError("email required")
    v = value.strip()
    if not v or len(v) > 254 or not _EMAIL_RE.match(v) or len(v.split("@")[0]) > 64:
        raise ValueError("invalid email address")
    return v.lower()


def mask_email(value: object) -> Optional[str]:
    """``philg@a42r.com`` -> ``ph***@a42r.com`` (``g***@gmail.com`` for a short local part), or None when the value
    is not an email address. Used where a person is told about THEIR OWN address without spelling it out."""
    try:
        norm = normalise_email(value)
    except ValueError:
        return None
    local, _, domain = norm.partition("@")
    return f"{local[:1 if len(local) < 4 else 2]}***@{domain}"


def check_header(name: str, value: str) -> str:
    if not isinstance(value, str) or "\r" in value or "\n" in value or "\0" in value:
        raise ValueError(f"illegal characters in {name}")
    return value


class Mailer(Protocol):
    def send(self, to: str, subject: str, text: str, html: Optional[str] = None) -> None: ...


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    sender: str
    security: str = "starttls"
    user: Optional[str] = None
    password: Optional[str] = None
    allow_insecure_auth: bool = False   # SMTP_ALLOW_INSECURE_AUTH: permit AUTH without TLS to a non-local host

    def insecure_auth_refused(self) -> bool:
        return bool(self.security == "none" and self.user and not self.allow_insecure_auth
                    and self.host.strip().lower() not in LOCAL_HOSTS)

    def __repr__(self) -> str:        # never print the password
        return f"SmtpConfig(host={self.host!r}, port={self.port}, user={self.user!r}, security={self.security!r})"


class SmtpMailer:
    def __init__(self, config: SmtpConfig, *, ssl_context: Optional[ssl.SSLContext] = None,
                 timeout: float = SMTP_TIMEOUT_S, local_hostname: str = "localhost"):
        self._c, self._ctx, self._timeout, self._local = config, ssl_context, timeout, local_hostname
        self._smtp = None

    def _insecure_auth_ok(self) -> bool:
        return not self._c.insecure_auth_refused()

    def abort(self) -> None:
        """Shuts the live socket (called by the delivery deadline); the blocked send then fails."""
        smtp = self._smtp
        try:
            if smtp is not None and smtp.sock is not None:
                smtp.sock.shutdown(2)
                smtp.sock.close()
        except Exception:  # noqa: BLE001
            pass

    def _build(self, to: str, subject: str, text: str, html: Optional[str]) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = check_header("From", self._c.sender)
        msg["To"] = check_header("To", to)
        msg["Subject"] = check_header("Subject", subject)
        msg["Message-ID"] = make_msgid(domain=self._c.sender.rsplit("@", 1)[-1])
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        return msg

    def send(self, to, subject, text, html=None) -> None:
        msg = self._build(to, subject, text, html)
        c = self._c
        if not self._insecure_auth_ok():
            raise ValueError("refusing to send credentials without TLS to a non-local host")
        ctx = self._ctx or ssl.create_default_context()
        ct = min(self._timeout, CONNECT_TIMEOUT_S)          # the constructor connects and reads the banner
        if c.security == "ssl":
            smtp = smtplib.SMTP_SSL(c.host, c.port, local_hostname=self._local, timeout=ct, context=ctx)
        else:
            smtp = smtplib.SMTP(c.host, c.port, local_hostname=self._local, timeout=ct)
        if smtp.sock is not None:
            smtp.sock.settimeout(self._timeout)             # the rest of the conversation may use the full timeout
        self._smtp = smtp
        with smtp:
            if c.security == "starttls":
                smtp.starttls(context=ctx)          # no silent downgrade: a server without STARTTLS is an error
            if c.user:
                smtp.login(c.user, c.password or "")
            smtp.send_message(msg, from_addr=c.sender, to_addrs=[to])


class FakeMailer:
    """Collects messages; ``fail`` (an exception, or a list consumed one per send) makes ``send`` raise."""

    def __init__(self, fail=None):
        self.sent: list[dict] = []
        self.fail = fail

    def send(self, to, subject, text, html=None) -> None:
        check_header("To", to)
        check_header("Subject", subject)
        f = self.fail
        if isinstance(f, list):
            f = f.pop(0) if f else None
        if f is not None:
            raise f
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})

    def to(self, addr: str) -> list[dict]:
        return [m for m in self.sent if m["to"].lower() == addr.lower()]


def config_from_env(settings) -> Optional[SmtpConfig]:
    if not getattr(settings, "smtp_host", None) or not getattr(settings, "smtp_from", None):
        return None
    sec = settings.smtp_security or "starttls"
    return SmtpConfig(host=settings.smtp_host, port=settings.smtp_port or DEFAULT_PORTS.get(sec, 587),
                      sender=settings.smtp_from, security=sec, user=settings.smtp_user or None,
                      password=settings.smtp_password or None,
                      allow_insecure_auth=bool(getattr(settings, "smtp_allow_insecure_auth", False)))


def _send_with_deadline(mailer, *args) -> None:
    """Runs ``mailer.send`` in a worker thread and gives up after ``SEND_DEADLINE_S`` of wall-clock time:
    TimeoutError is raised and, once connected, the mailer's socket is shut down (``abort``), so a slow server
    cannot hold the scheduler lease much longer. Limits: ``abort`` cannot reach the connect/banner phase (that
    phase has its own ``CONNECT_TIMEOUT_S`` socket timeout, so a hang there outlives the deadline by at most
    that), and a send that was already accepted by the server may still complete after we gave up, so the
    retry can deliver a DUPLICATE. SMTP's per-operation timeouts do not bound the whole conversation."""
    box: list = []

    def run():
        try:
            mailer.send(*args)
            box.append(None)
        except BaseException as e:  # noqa: BLE001
            box.append(e)

    t = threading.Thread(target=run, name="smsgw-mail-send", daemon=True)
    t.start()
    t.join(SEND_DEADLINE_S)
    if t.is_alive():
        abort = getattr(mailer, "abort", None)
        if abort:
            abort()
        raise TimeoutError("mail send exceeded its deadline")
    if box and box[0] is not None:
        raise box[0]


class MailService:
    """Effective SMTP configuration, admin settings, the outbox queue and its delivery step."""

    def __init__(self, settings_repo, outbox, crypto, settings, now: Callable[[], float] = time.time, *,
                 mailer: Optional[Mailer] = None,
                 mailer_factory: Callable[[SmtpConfig], Mailer] = SmtpMailer):
        self._settings_repo, self._outbox, self._crypto, self._settings = settings_repo, outbox, crypto, settings
        self._now, self._injected, self._factory = now, mailer, mailer_factory

    # ---- configuration ----
    def _db_config(self) -> Optional[SmtpConfig]:
        raw = self._settings_repo.get(SETTING_KEY)
        if not raw:
            return None
        try:
            d = json.loads(raw)
            pw = None
            if d.get("password_enc"):
                pw = self._crypto.decrypt(base64.b64decode(d["password_enc"]), PASSWORD_AAD).decode()
            return SmtpConfig(host=d["host"], port=int(d["port"]), sender=d["from"], security=d["security"],
                              user=d.get("user") or None, password=pw,
                              allow_insecure_auth=bool(getattr(self._settings, "smtp_allow_insecure_auth", False)))
        except Exception as e:  # noqa: BLE001
            log.error("mail: stored SMTP settings unusable: %s", type(e).__name__)
            return None

    def config(self) -> Optional[SmtpConfig]:
        if self._settings_repo.get(SETTING_KEY):
            return self._db_config()                # the settings page overrides env as a whole
        return config_from_env(self._settings)

    def source(self) -> str:
        if self._settings_repo.get(SETTING_KEY):
            return "settings"
        return "env" if config_from_env(self._settings) else "none"

    def configured(self) -> bool:
        return self._injected is not None or self.config() is not None

    def _mailer(self) -> Optional[Mailer]:
        if self._injected is not None:
            return self._injected
        cfg = self.config()
        return self._factory(cfg) if cfg else None

    def describe(self) -> dict:
        cfg = self.config()
        return {"configured": self.configured(), "source": self.source(),
                "host": cfg.host if cfg else "", "port": cfg.port if cfg else None,
                "user": (cfg.user or "") if cfg else "", "from": cfg.sender if cfg else "",
                "security": cfg.security if cfg else "starttls",
                "password_set": bool(cfg and cfg.password)}

    def update(self, *, host: str, port: Optional[int], user: str, sender: str, security: str,
               password: Optional[str]) -> None:
        """Validated by the caller. ``password`` None keeps the currently effective one; '' clears it."""
        sec = security
        pw = password if password is not None else ((self.config() or SmtpConfig("", 0, "")).password or "")
        d = {"host": host, "port": port or DEFAULT_PORTS[sec], "from": sender, "security": sec, "user": user or ""}
        if pw:
            d["password_enc"] = base64.b64encode(self._crypto.encrypt(pw.encode(), PASSWORD_AAD)).decode()
        self._settings_repo.set(SETTING_KEY, json.dumps(d))

    def clear(self) -> None:
        self._settings_repo.delete(SETTING_KEY)

    # ---- sending ----
    def send(self, to: str, subject: str, text: str, html: Optional[str] = None) -> bool:
        """Queue one message. False (nothing queued) when SMTP is not configured or the header is illegal."""
        if not self.configured():
            return False
        try:
            check_header("To", to)
            check_header("Subject", subject)
        except ValueError:
            return False
        payload = json.dumps({"to": to, "subject": subject, "text": text, "html": html}).encode()
        self._outbox.add(self._crypto.encrypt(payload, OUTBOX_AAD), int(self._now()))
        return True

    def discard_pending_for(self, to: Optional[str]) -> int:
        """Drops queued (not yet sent) messages addressed to ``to`` (e.g. the account was deleted)."""
        if not to:
            return 0
        n, want = 0, to.strip().lower()
        for row in self._outbox.list_pending():
            try:
                d = json.loads(self._crypto.decrypt(row.payload_enc, OUTBOX_AAD))
            except Exception:  # noqa: BLE001
                continue
            if str(d.get("to", "")).strip().lower() == want:
                self._outbox.delete(row.id)
                n += 1
        return n

    def send_now(self, to: str, subject: str, text: str) -> None:
        """Synchronous (bounded by the 10 s SMTP timeouts); only for the admin's "send test email"."""
        m = self._mailer()
        if m is None:
            raise RuntimeError("smtp not configured")
        m.send(to, subject, text)

    def deliver_due(self, now: float, budget_s: float = 30.0, max_rows: int = 20) -> int:
        """The scheduler's outbox step. Returns how many messages were delivered."""
        start, sent = time.monotonic(), 0
        for row in self._outbox.due(int(now), max_rows):
            if time.monotonic() - start >= budget_s:
                break
            if not self._outbox.claim(row.id, expected_next_ts=row.next_attempt_ts, new_next_ts=int(now) + CLAIM_S):
                continue
            attempt = row.attempts + 1
            try:
                d = json.loads(self._crypto.decrypt(row.payload_enc, OUTBOX_AAD))
                m = self._mailer()
                if m is None:
                    raise RuntimeError("smtp not configured")
                _send_with_deadline(m, d["to"], d["subject"], d["text"], d.get("html"))
            except Exception as e:  # noqa: BLE001  (type only: messages may carry addresses)
                if attempt >= MAX_ATTEMPTS:
                    self._outbox.fail(row.id)
                    log.error("mail: giving up on a message after %d attempts: %s", attempt, type(e).__name__)
                else:
                    self._outbox.retry_at(row.id, int(now) + BACKOFF_S[min(attempt, len(BACKOFF_S)) - 1])
                    log.warning("mail: delivery attempt %d failed: %s", attempt, type(e).__name__)
                continue
            self._outbox.delete(row.id)
            sent += 1
        return sent
