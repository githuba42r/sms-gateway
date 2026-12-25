"""``GET /api/v1/events``: Server-Sent Events stream of live updates for the signed-in user (Task 48).

Auth: the browser session cookie, or an API token with scope ``read`` (a device-restricted token only sees events of
its device). An extension token (key proof checked at connect, like any request) gets ONLY ``contacts.synced`` and
``contacts.changed`` (spec 2026-12-26-extension-oauth-design.md §8.2; filtered in the subscriber, so no other event can
reach it), comment-only keepalives and ``contacts.changed {"reason":"resync"}`` in place of ``resync``. Administrators get 403 (there are no admin events). Every ``recheck_s`` seconds the stream re-reads the
account (and the token): a blocked / disabled / deleted account, a role change to admin or a revoked token ends it.

Each open stream holds one waitress worker thread; ``SSE_MAX_STREAMS`` (server) and ``SSE_MAX_STREAMS_PER_ACCOUNT``
cap them (429 beyond). ``WAITRESS_THREADS`` must stay above ``SSE_MAX_STREAMS`` (config.py checks it) so normal requests
always find a free thread.

Task 50 (intermediaries such as Cloudflare Tunnel): the greeting is one ~2 KB chunk ending in a first ``ping``; while idle
the stream sends ``: keepalive`` + ``event: ping`` (data ``{}``, no id) every ``SSE_KEEPALIVE_S``; a stream is ended after
``SSE_MAX_STREAM_S``. INFO log lines record every open (short account id, browser family, resumed?) and close (duration,
events sent, reason: client_disconnect / server_cap / account_blocked / token_revoked / shutdown), never ids in full, the
user-agent string, cookies or event content.
"""
from __future__ import annotations

import logging
from typing import Callable

from flask import Blueprint, Response, g, jsonify, request

from ..live import EXTENSION_EVENTS, LiveHub, TooManyStreams, frame, monotonic
from ..ratelimit import client_key
from .admin import Services, abort_json, forbid_admin, is_extension_token, resolve_principal

log = logging.getLogger(__name__)
RETRY_MS = 3000
PAD_BYTES = 2048
PING = "event: ping\ndata: {}\n\n"           # no id: never moves the client's resume point
GREETING = f"retry: {RETRY_MS}\n:{' ' * PAD_BYTES}\n: connected\n\n" + PING
KEEPALIVE = ": keepalive\n" + PING
# Extension-token streams (spec 2026-12-26-extension-oauth-design.md §8.2) carry no event type but contacts.synced and
# contacts.changed: their greeting and keepalive are comments only (no `ping` event), and a needed `resync` is sent as
# contacts.changed {"reason":"resync"} (the extension re-reads its contacts conditionally).
EXT_GREETING = f"retry: {RETRY_MS}\n:{' ' * PAD_BYTES}\n: connected\n\n"
EXT_KEEPALIVE = ": keepalive\n\n"
EXT_RESYNC = ("contacts.changed", '{"reason":"resync"}')


def ua_family(ua: str) -> str:
    """A coarse browser family for the log (never the user-agent string itself)."""
    if not ua:
        return "none"
    for needle, fam in (("Edg/", "edge"), ("Firefox/", "firefox"), ("FxiOS/", "firefox"), ("Chrome/", "chrome"),
                        ("CriOS/", "chrome"), ("Safari/", "safari"), ("curl/", "curl"), ("okhttp/", "okhttp"),
                        ("python", "python")):
        if needle in ua:
            return fam
    return "other"


def make_events_blueprint(services: Services, hub: LiveHub,
                          clock: Callable[[], float] = monotonic) -> Blueprint:
    bp = Blueprint("v1_events", __name__)

    @bp.get("/api/v1/events")
    def events():
        resolve_principal(services)
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()
        token_id, restrict, only = None, None, None
        if g.auth_via == "token":
            if "read" not in g.api_token.scopes:
                abort_json(403, "token lacks read scope")
            token_id, restrict = g.api_token.id, g.api_token.device_id
            if is_extension_token(g.api_token):
                only = EXTENSION_EVENTS            # the filter lives in the subscriber: replay and live dispatch
        ext = only is not None
        greeting, keepalive = (EXT_GREETING, EXT_KEEPALIVE) if ext else (GREETING, KEEPALIVE)

        def resync_frame() -> str:
            return frame(*EXT_RESYNC, hub.current_id()) if ext else frame("resync", "{}", hub.current_id())
        account_id = g.account.id
        last = request.headers.get("Last-Event-ID") or request.args.get("last_event_id") or None
        try:
            sub, replay, resync = hub.subscribe(account_id, restrict, last, ip=client_key(), only_events=only)
        except TooManyStreams as e:
            log.info("live stream refused: account=%s too many streams (%s)", account_id[:8], e.scope)
            resp = jsonify(error="too_many_streams", scope=e.scope)
            resp.status_code = 429
            resp.headers["Retry-After"] = "30"
            return resp
        disconnected = request.environ.get("waitress.client_disconnected")
        repos, now = services.repos, services.now
        short = account_id[:8]
        log.info("live stream opened: account=%s ua=%s resumed=%s resync=%s via=%s", short,
                 ua_family(request.headers.get("User-Agent", "")), "yes" if last else "no",
                 "yes" if resync else "no", "extension" if ext else g.auth_via)
        t0 = clock()
        st = {"reason": "client_disconnect", "events": 0, "logged": False}

        def closed() -> None:
            if not st["logged"]:
                st["logged"] = True
                log.info("live stream closed: account=%s duration=%ds events=%d reason=%s", short,
                         int(clock() - t0), st["events"], st["reason"])

        def still_allowed() -> bool:
            acct = repos.accounts.get(account_id)
            if acct is None or acct.status != "active" or acct.role == "admin":
                st["reason"] = "account_blocked"
                return False
            if token_id is not None:
                tok = repos.tokens.get(token_id)
                if tok is None or tok.revoked or "read" not in tok.scopes or tok.account_id != account_id:
                    st["reason"] = "token_revoked"
                    return False
            return True

        def stream():
            try:
                # ONE chunk, written and flushed at once: the reconnect delay, a ~2 KB comment (pushes proxies with a
                # small buffering threshold to pass the stream on) and a first ping, so the page knows the stream
                # works as soon as it is really delivered.
                yield greeting
                if resync:
                    st["events"] += 1
                    yield resync_frame()
                for ev in replay:
                    st["events"] += 1
                    yield frame(ev.event, ev.data, hub.event_id(ev.seq))
                last_out = last_check = clock()
                while True:
                    items, rs = sub.wait(hub.tick_s)
                    if sub.closed:
                        st["reason"] = "shutdown"
                        return
                    if rs:
                        st["events"] += 1
                        yield resync_frame()
                    for ev in items:
                        st["events"] += 1
                        yield frame(ev.event, ev.data, hub.event_id(ev.seq))
                    t = clock()
                    if items or rs:
                        last_out = t
                    hub.sweep(now())
                    if t - last_check >= hub.recheck_s:
                        last_check = t
                        if not still_allowed():
                            return
                    if disconnected is not None and disconnected():
                        st["reason"] = "client_disconnect"
                        return
                    if hub.max_age_s and t - t0 >= hub.max_age_s:
                        st["reason"] = "server_cap"      # the browser reconnects and resumes from its last id
                        return
                    if t - last_out >= hub.keepalive_s:
                        last_out = t
                        yield keepalive
            finally:
                hub.unsubscribe(sub)
                closed()

        def on_close() -> None:
            hub.unsubscribe(sub)
            closed()

        resp = Response(stream(), mimetype="text/event-stream")
        resp.call_on_close(on_close)   # also when the body was never iterated (idempotent)
        resp.headers["Content-Type"] = "text/event-stream; charset=utf-8"
        resp.headers["Cache-Control"] = "no-cache, no-store, no-transform"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    return bp
