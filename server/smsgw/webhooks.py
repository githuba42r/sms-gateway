"""Signed webhooks: event fan-out, retrying delivery and the SSRF guard.

Event bodies are built when the event fires and stored encrypted (aad = delivery id), so a
delivery is self-contained. ``deliver_due`` is driven by the scheduler.

SSRF / DNS-rebinding: the target is resolved and validated immediately before *every* attempt
and the connection is then made to the validated IP (``pinned_post``), never by re-resolving
the name, so the answer that was checked is the address that is dialled.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import urllib3

from .db.repos import Webhook, WebhookDelivery
from .db.sql_common import new_id
from .phone import normalise_number

log = logging.getLogger(__name__)

EVENTS = ("message.received", "message.sent", "message.delivered", "message.failed",
          "device.offline")
TEST_EVENT = "webhook.test"
MAX_WEBHOOKS = 20
MAX_ATTEMPTS = 6
BACKOFF_S = [10, 60, 300, 900, 1800, 3600]   # wait after attempt n is BACKOFF_S[n-1]
TIMEOUT_S = 10
ATTEMPT_DEADLINE_S = 15      # wall clock for one delivery attempt (all addresses)
BATCH_DEADLINE_S = 30        # wall clock for one deliver_due call
BATCH_LIMIT = 50             # rows per deliver_due call
MAX_IPS = 3                  # addresses tried per attempt
RESPONSE_CAP = 1024
PREFIX_CHARS = 200
MAX_TEMPLATE = 4096
MAX_URL = 2048
USER_AGENT = "smsgateway-webhook/1"
_PLACEHOLDER = re.compile(r"\{\{(from|to|text|device|event|sim|attachment_count)\}\}")
_SAMPLE = {"from": "+61400000001", "to": "+61400000002", "text": "sample text",
           "device": "Pixel", "event": "message.received", "sim": "+61400000002", "attachment_count": "0"}
# 64:ff9b:1::/48 (RFC 8215 local-use NAT64) is deliberately absent: its IPv4 sits at bits
# 48-63/72-87 (RFC 6052), not the low 32, so it is always rejected via the is_global check.
# ::ffff:0:0:0/96 is the SIIT "IPv4-translated" range (RFC 2765/7915): Python calls it global, but a stateless
# translator on the path maps it onto the embedded IPv4 address, so it is judged by that address too (Task 39).
_EMBEDDED_V4 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("::/96"),
                ipaddress.ip_network("::ffff:0:0:0/96"))


@dataclass(frozen=True)
class _TestDevice:
    id: str = "test"
    name: str = "Test device"


class WebhookError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


# ---------------------------------------------------------------- SSRF guard
def _ip_allowed(ip) -> bool:
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif any(ip in n for n in _EMBEDDED_V4):   # NAT64 / IPv4-compatible: judge the v4 part
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


def resolve_target(url: str, allow_private: bool, resolver=socket.getaddrinfo) -> list[str]:
    """Validate ``url`` and return the resolved addresses (all of which passed the check)."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise ValueError("invalid url")
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("url must be http or https")
    if u.scheme == "http" and not allow_private:
        raise ValueError("https is required")
    if "@" in u.netloc or u.username is not None or u.password is not None:
        raise ValueError("credentials in url are not allowed")
    host = u.hostname
    if not host:
        raise ValueError("url has no host")
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise ValueError("host does not resolve") from e
    except ValueError as e:
        raise ValueError("invalid url") from e
    ips: list[str] = []
    for info in infos:
        addr = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError as e:
            raise ValueError("unparseable address") from e
        if not allow_private and not _ip_allowed(ip):
            raise ValueError("target address is not allowed")
        if addr not in ips:
            ips.append(addr)
    if not ips:
        raise ValueError("host does not resolve")
    return ips


def validate_target(url: str, allow_private: bool, resolver=socket.getaddrinfo) -> None:
    resolve_target(url, allow_private, resolver)


def _tracked(base, registry):
    class Tracked(base):
        def _new_conn(self):
            sock = super()._new_conn()
            # A dup survives wrap_socket() detaching the raw fd, so the watchdog can still
            # shut the connection down during the TLS handshake and the exchange.
            registry.append(sock.dup())
            return sock
    return Tracked


def _abort(registry) -> None:
    for c in list(registry):
        try:
            c.shutdown(socket.SHUT_RDWR)
        except Exception:  # noqa: BLE001
            pass


def _call_with_timeout(fn, timeout: float):
    """Run ``fn`` in a daemon thread; raise TimeoutError if it takes longer than ``timeout``."""
    box: dict = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(max(0.0, timeout))
    if t.is_alive():
        raise TimeoutError("deadline exceeded")
    if "e" in box:
        raise box["e"]
    return box["v"]


def pinned_post(url: str, headers: dict, body: bytes, timeout: float, ip: str,
                deadline: float = ATTEMPT_DEADLINE_S,
                ca_certs: Optional[str] = None) -> tuple[int, str]:
    """POST to ``ip`` while presenting the URL's host as Host header / SNI / cert name.

    No redirects are followed and at most RESPONSE_CAP bytes of the response are read. The
    whole exchange (connect, TLS, headers, body) is bounded by ``deadline`` seconds of wall
    clock: a watchdog shuts the sockets down when it passes (socket timeouts alone only bound
    each single read, so a slow-loris endpoint could otherwise hold the attempt open).
    """
    u = urlsplit(url)
    host, https = u.hostname, u.scheme == "https"
    port = u.port or (443 if https else 80)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    hdrs = dict(headers)
    shown = f"[{host}]" if ":" in host else host
    hdrs["Host"] = shown if port == (443 if https else 80) else f"{shown}:{port}"
    t = max(0.1, min(timeout, deadline))
    kw: dict[str, Any] = dict(port=port, timeout=urllib3.Timeout(connect=t, read=t),
                              retries=False, maxsize=1)
    if https:
        pool: Any = urllib3.HTTPSConnectionPool(ip, server_hostname=host, assert_hostname=host,
                                                cert_reqs="CERT_REQUIRED", ca_certs=ca_certs, **kw)
    else:
        pool = urllib3.HTTPConnectionPool(ip, **kw)
    registry: list = []
    pool.ConnectionCls = _tracked(pool.ConnectionCls, registry)
    fired = threading.Event()

    def _fire():
        fired.set()
        _abort(registry)

    timer = threading.Timer(max(0.1, deadline), _fire)
    timer.daemon = True
    timer.start()
    try:
        resp = pool.urlopen("POST", path, body=body, headers=hdrs, redirect=False, retries=False,
                            preload_content=False, assert_same_host=False)
        try:
            data = resp.read(RESPONSE_CAP)
        finally:
            resp.close()
        return resp.status, data.decode("utf-8", "replace")   # a fully read reply stands
    except Exception:
        if fired.is_set():
            raise TimeoutError("attempt deadline exceeded") from None
        raise
    finally:
        timer.cancel()
        pool.close()
        for c in registry:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------- templates
def _render_value(v, vars_: dict):
    if isinstance(v, str):
        return _PLACEHOLDER.sub(lambda m: vars_.get(m.group(1), ""), v)
    if isinstance(v, list):
        return [_render_value(x, vars_) for x in v]
    if isinstance(v, dict):
        return {k: _render_value(x, vars_) for k, x in v.items()}
    return v


def render_template(template: str, vars_: dict) -> Any:
    """Substitute into the *values* of the parsed JSON template, so inserted text can never
    alter the JSON structure; re-serialising does the escaping."""
    return _render_value(json.loads(template), {k: "" if v is None else str(v)
                                                for k, v in vars_.items()})


def _check_template(t: Any) -> Optional[str]:
    if t is None:
        return None
    if not isinstance(t, str) or len(t) > MAX_TEMPLATE:
        raise WebhookError(422, "bad_template", f"template must be a JSON string <= {MAX_TEMPLATE}")
    try:
        render_template(t, _SAMPLE)
    except (ValueError, RecursionError):
        raise WebhookError(422, "bad_template", "template is not valid JSON") from None
    return t


def _dump(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def _clean(s: str) -> str:
    return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in s)[:PREFIX_CHARS]


# ---------------------------------------------------------------- service
class WebhookService:
    def __init__(self, repos, crypto, settings, now: Callable[[], float], *,
                 transport: Optional[Callable] = None, resolver=socket.getaddrinfo):
        self._r, self._crypto, self._settings, self._now = repos, crypto, settings, now
        self._transport, self._resolver = transport, resolver
        self.mms = None          # MmsService (set by the app factory): MMS metadata in message payloads

    # ---- helpers ----
    def _allow_private(self) -> bool:
        return bool(self._settings.allow_private_webhooks)

    def _canon(self, raw: str) -> str:
        try:
            return normalise_number(raw, self._settings.default_region)
        except ValueError:
            return raw

    def _blind(self, account_id: str, number: str) -> str:
        return self._crypto.blind_index(account_id, self._canon(number))

    def _secret(self, w: Webhook) -> bytes:
        return self._crypto.decrypt(w.secret_enc, w.id.encode())

    def _sim(self, device, sub_id: Optional[int]) -> tuple[Optional[int], Optional[str]]:
        sims = self._r.devices.list_sims(device.id)
        if sub_id is None:
            sub_id = device.default_sim
        if sub_id is None:
            sub_id = next((s.subscription_id for s in sims if s.is_default), None)
        for s in sims:
            if s.subscription_id == sub_id and s.number_enc:
                try:
                    return sub_id, self._crypto.decrypt(s.number_enc, device.id.encode()).decode()
                except Exception:  # noqa: BLE001
                    break
        return sub_id, None

    # ---- event intake ----
    def on_event(self, event: str, payload: dict) -> None:
        try:
            if event in EVENTS:
                self._on_event(event, payload)
        except Exception as e:  # noqa: BLE001  (never break the producer; log the type only)
            log.error("webhooks: event %s not enqueued: %s", event, e.__class__.__name__)

    def _on_event(self, event: str, p: dict) -> None:
        account_id = p["account_id"]
        device = self._r.devices.get(p["device_id"])
        if device is None or device.account_id != account_id:
            return
        owner = self._r.accounts.get(account_id)
        if owner is None or owner.status != "active":
            return
        sub_id, number = None, None
        msg: Optional[dict] = None
        if event == "message.received":
            m = self._r.messages.get(p["message_id"])
            if m is None:
                return
            aad = m.id.encode()
            sub_id, number = self._sim(device, m.sim_subscription_id)
            msg = {"direction": "in", "from": self._crypto.decrypt(m.address_enc, aad).decode(),
                   "to": number, "text": self._crypto.decrypt(m.body_enc, aad).decode(),
                   "ts_ms": m.ts_ms, "id": m.id}
            if self.mms is not None:              # MMS: kind/subject/attachment metadata with a url, never content
                msg.update(self.mms.webhook_fields(message=m))
        elif event == "device.offline":
            sub_id, number = self._sim(device, None)
        else:
            j = self._r.jobs.get(p["job_id"])
            if j is None:
                return
            sub_id, number = self._sim(device, j.sim_subscription_id)
            msg = {"direction": "out", "from": number,
                   "to": self._crypto.decrypt(j.to_enc, j.id.encode()).decode(),
                   "text": self._crypto.decrypt(j.text_enc, j.id.encode()).decode(),
                   "ts_ms": int(j.updated_ts) * 1000,   # jobs only keep seconds: best effort
                   "id": j.id}
            if self.mms is not None:
                msg.update(self.mms.webhook_fields(job=j))
        blind = self._blind(account_id, number) if number else None
        for w in self._r.webhooks.list_matching(account_id, device.id, event, blind):
            self._enqueue(w, event, device, sub_id, number, msg)

    def _enqueue(self, w: Webhook, event: str, device, sub_id, number, msg) -> WebhookDelivery:
        did, now = uuid.uuid4().hex, int(self._now())
        body: dict[str, Any] = {"id": did, "event": event, "created_ts": now,
                                "device": {"id": device.id, "name": device.name},
                                "sim": {"subscription_id": sub_id}}
        if number:
            body["sim"]["number"] = number
        if msg is not None:
            body["message"] = msg
        if w.template:
            m = msg or {}
            out = render_template(w.template, {"from": m.get("from"), "to": m.get("to"),
                                               "text": m.get("text"), "device": device.name,
                                               "event": event, "sim": number,
                                               "attachment_count": len(m.get("attachments") or ())})
        else:
            out = body
        return self._r.webhooks.add_delivery(WebhookDelivery(
            id=did, webhook_id=w.id, event=event,
            payload_enc=self._crypto.encrypt(_dump(out), did.encode()), status="pending",
            attempt=0, next_attempt_ts=now, created_ts=now))

    def send_test(self, w: Webhook) -> WebhookDelivery:
        dev = self._r.devices.get(w.device_id) if w.device_id else None
        device = dev or _TestDevice()
        msg = {"direction": "in", "from": "+61400000001", "to": "+61400000002",
               "text": "Test message from SMS Gateway", "ts_ms": int(self._now()) * 1000,
               "id": "test"}
        return self._enqueue(w, TEST_EVENT, device, None, "+61400000002", msg)

    # ---- delivery ----
    def deliver_due(self, now: float, budget_s: Optional[float] = None) -> int:
        """Attempt up to BATCH_LIMIT due deliveries, stopping after BATCH_DEADLINE_S of wall
        clock; whatever is left stays due for the next tick."""
        start, n, tried = time.monotonic(), 0, 0
        limit_s = BATCH_DEADLINE_S if budget_s is None else min(BATCH_DEADLINE_S, budget_s)
        for d in self._r.webhooks.list_due_deliveries(int(now), BATCH_LIMIT):
            if tried and time.monotonic() - start >= limit_s:
                break
            tried += 1
            try:
                self._deliver(d, int(now))
                n += 1
            except Exception as e:  # noqa: BLE001
                log.error("webhooks: delivery %s errored: %s", d.id, e.__class__.__name__)
        return n

    def _deliver(self, d: WebhookDelivery, now: int) -> None:
        w = self._r.webhooks.get(d.webhook_id)
        if w is None or not w.enabled:
            self._r.webhooks.update_delivery(d.id, status="failed", attempt=d.attempt,
                                             next_attempt_ts=None, response_prefix="webhook_disabled")
            return
        owner = self._r.accounts.get(w.account_id)
        if owner is None or owner.status != "active":
            self._r.webhooks.update_delivery(d.id, status="failed", attempt=d.attempt,
                                             next_attempt_ts=None, response_prefix="owner_disabled")
            return
        attempt = d.attempt + 1
        status: Optional[int] = None
        prefix = ""
        started = time.monotonic()      # the attempt clock covers DNS too
        try:
            ips = _call_with_timeout(
                lambda: resolve_target(w.url, self._allow_private(), self._resolver),
                ATTEMPT_DEADLINE_S)
        except ValueError as e:
            prefix = _clean(f"blocked: {e}")
        except Exception as e:  # noqa: BLE001
            prefix = _clean(f"error: {e.__class__.__name__}")
        else:
            try:   # any failure here (decrypt included) is a failed attempt, never a stuck row
                body = self._crypto.decrypt(d.payload_enc, d.id.encode())
                sig = hmac.new(self._secret(w), body, hashlib.sha256).hexdigest()
                headers = {"Content-Type": "application/json", "X-Signature": f"sha256={sig}",
                           "X-Webhook-Event": d.event, "X-Webhook-Delivery": d.id,
                           "User-Agent": USER_AGENT}
                status, text = self._post(w.url, headers, body, ips, started)
                prefix = _clean(text)
            except Exception as e:  # noqa: BLE001
                status = None
                prefix = _clean(f"error: {e.__class__.__name__}")
                log.error("webhook delivery %s attempt failed: %s", d.id, e.__class__.__name__)
        if status is not None and 200 <= status < 300:
            st, nxt = "delivered", None
        elif attempt >= MAX_ATTEMPTS:
            st, nxt = "failed", None
        else:
            st, nxt = "pending", now + BACKOFF_S[attempt - 1]
        self._r.webhooks.update_delivery(d.id, status=st, attempt=attempt, next_attempt_ts=nxt,
                                         response_status=status, response_prefix=prefix)
        log.info("webhook delivery %s attempt %d -> %s (http %s)", d.id, attempt, st, status)

    def _post(self, url, headers, body, ips, started: Optional[float] = None) -> tuple[int, str]:
        if self._transport is not None:
            return self._transport(url, headers, body, TIMEOUT_S)
        start, last = (started if started is not None else time.monotonic()), None
        for ip in ips[:MAX_IPS]:
            left = ATTEMPT_DEADLINE_S - (time.monotonic() - start)
            if left <= 0:
                break
            try:
                return pinned_post(url, headers, body, TIMEOUT_S, ip, deadline=left)
            except Exception as e:  # noqa: BLE001  (try the next validated address)
                last = e
        raise last or TimeoutError("attempt deadline exceeded")

    def prune_deliveries(self, now: float, keep_days: int = 14, keep_per_webhook: int = 200) -> int:
        return self._r.webhooks.prune_deliveries(int(now) - keep_days * 86400, keep_per_webhook)

    # ---- CRUD ----
    def _validate_url(self, url) -> str:
        try:
            validate_target(url, self._allow_private(), self._resolver)
        except ValueError as e:
            raise WebhookError(422, "bad_url", str(e)) from None
        return url

    @staticmethod
    def _events(v) -> list[str]:
        if (not isinstance(v, list) or not v or not all(isinstance(e, str) for e in v)
                or not set(v) <= set(EVENTS)):
            raise WebhookError(422, "bad_events", f"events must be a non-empty subset of {list(EVENTS)}")
        return sorted(set(v), key=EVENTS.index)

    def _sim_number(self, w_id: str, account_id: str, raw) -> tuple[Optional[str], Optional[bytes]]:
        if raw is None:
            return None, None
        try:
            num = normalise_number(raw, self._settings.default_region)
        except ValueError:
            raise WebhookError(422, "bad_sim_number") from None
        return (self._crypto.blind_index(account_id, num),
                self._crypto.encrypt(num.encode(), w_id.encode()))

    def _device(self, account_id: str, device_id, restrict: Optional[str]) -> Optional[str]:
        if restrict is not None:
            if device_id not in (None, restrict):
                raise WebhookError(403, "token_device_restricted")
            device_id = restrict
        if device_id is None:
            return None
        d = self._r.devices.get(device_id) if isinstance(device_id, str) else None
        if d is None or d.account_id != account_id:
            raise WebhookError(422, "bad_device")
        return device_id

    def create(self, account, restrict_device: Optional[str], b: dict) -> tuple[Webhook, str]:
        if len(self._r.webhooks.list_for_account(account.id)) >= MAX_WEBHOOKS:
            raise WebhookError(409, "too_many_webhooks", f"max {MAX_WEBHOOKS}")
        url = self._validate_url(b.get("url"))
        events = self._events(b.get("events"))
        template = _check_template(b.get("template"))
        device_id = self._device(account.id, b.get("device_id"), restrict_device)
        enabled = b.get("enabled", True)
        if not isinstance(enabled, bool):
            raise WebhookError(422, "bad_enabled")
        wid = new_id()
        blind, enc = self._sim_number(wid, account.id, b.get("sim_number"))
        secret = "whsec_" + secrets.token_urlsafe(32)
        w = Webhook(id=wid, account_id=account.id, url=url,
                    secret_enc=self._crypto.encrypt(secret.encode(), wid.encode()),
                    events=events, device_id=device_id, sim_number_blind=blind,
                    sim_number_enc=enc, template=template, enabled=enabled)
        self._r.webhooks.create(w)
        if len(self._r.webhooks.list_for_account(account.id)) > MAX_WEBHOOKS:   # lost a race
            self._r.webhooks.delete(wid)
            raise WebhookError(409, "too_many_webhooks", f"max {MAX_WEBHOOKS}")
        return w, secret

    def update(self, w: Webhook, restrict_device: Optional[str], b: dict) -> Webhook:
        ch: dict[str, Any] = {}
        if "url" in b:
            ch["url"] = self._validate_url(b["url"])
        if "events" in b:
            ch["events"] = self._events(b["events"])
        if "template" in b:
            ch["template"] = _check_template(b["template"])
        if "enabled" in b:
            if not isinstance(b["enabled"], bool):
                raise WebhookError(422, "bad_enabled")
            ch["enabled"] = b["enabled"]
        if "device_id" in b:
            if restrict_device is not None:
                raise WebhookError(403, "token_device_restricted")
            ch["device_id"] = self._device(w.account_id, b["device_id"], None)
        if "sim_number" in b:
            ch["sim_number_blind"], ch["sim_number_enc"] = self._sim_number(
                w.id, w.account_id, b["sim_number"])
        w = dataclasses.replace(w, **ch)
        self._r.webhooks.update(w)
        return w

    def view(self, w: Webhook) -> dict:
        num = None
        if w.sim_number_enc:
            try:
                num = self._crypto.decrypt(w.sim_number_enc, w.id.encode()).decode()
            except Exception:  # noqa: BLE001
                num = None
        return {"id": w.id, "url": w.url, "events": list(w.events), "device_id": w.device_id,
                "sim_number": num, "template": w.template, "enabled": w.enabled}

    @staticmethod
    def delivery_view(d: WebhookDelivery) -> dict:
        return {"id": d.id, "event": d.event, "status": d.status, "attempt": d.attempt,
                "response_status": d.response_status, "response_prefix": d.response_prefix,
                "next_attempt_ts": d.next_attempt_ts, "created_ts": d.created_ts}
