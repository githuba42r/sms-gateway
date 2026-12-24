"""``GET /api/v1/events``: Server-Sent Events stream of live updates for the signed-in user (Task 48).

Auth: the browser session cookie, or an API token with scope ``read`` (a device-restricted token only sees events of
its device). Administrators get 403 (there are no admin events). Every ``recheck_s`` seconds the stream re-reads the
account (and the token): a blocked / disabled / deleted account, a role change to admin or a revoked token ends it.

Each open stream holds one waitress worker thread; ``SSE_MAX_STREAMS`` (server) and ``SSE_MAX_STREAMS_PER_ACCOUNT``
cap them (429 beyond). ``WAITRESS_THREADS`` must stay above ``SSE_MAX_STREAMS`` (config.py checks it) so normal requests
always find a free thread.
"""
from __future__ import annotations

import logging
from typing import Callable

from flask import Blueprint, Response, g, jsonify, request

from ..live import LiveHub, TooManyStreams, frame, monotonic
from .admin import Services, abort_json, forbid_admin, resolve_principal

log = logging.getLogger(__name__)
RETRY_MS = 3000


def make_events_blueprint(services: Services, hub: LiveHub,
                          clock: Callable[[], float] = monotonic) -> Blueprint:
    bp = Blueprint("v1_events", __name__)

    @bp.get("/api/v1/events")
    def events():
        resolve_principal(services)
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()
        token_id, restrict = None, None
        if g.auth_via == "token":
            if "read" not in g.api_token.scopes:
                abort_json(403, "token lacks read scope")
            token_id, restrict = g.api_token.id, g.api_token.device_id
        account_id = g.account.id
        last = request.headers.get("Last-Event-ID") or request.args.get("last_event_id") or None
        try:
            sub, replay, resync = hub.subscribe(account_id, restrict, last)
        except TooManyStreams as e:
            resp = jsonify(error="too_many_streams", scope=e.scope)
            resp.status_code = 429
            resp.headers["Retry-After"] = "30"
            return resp
        disconnected = request.environ.get("waitress.client_disconnected")
        repos, now = services.repos, services.now

        def still_allowed() -> bool:
            acct = repos.accounts.get(account_id)
            if acct is None or acct.status != "active" or acct.role == "admin":
                return False
            if token_id is not None:
                tok = repos.tokens.get(token_id)
                if tok is None or tok.revoked or "read" not in tok.scopes or tok.account_id != account_id:
                    return False
            return True

        def stream():
            try:
                yield f"retry: {RETRY_MS}\n: connected\n\n"
                if resync:
                    yield frame("resync", "{}", hub.current_id())
                for ev in replay:
                    yield frame(ev.event, ev.data, hub.event_id(ev.seq))
                last_out = last_check = clock()
                while True:
                    items, rs = sub.wait(hub.tick_s)
                    if sub.closed:
                        return
                    if rs:
                        yield frame("resync", "{}", hub.current_id())
                    for ev in items:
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
                        return
                    if t - last_out >= hub.keepalive_s:
                        last_out = t
                        yield ": keepalive\n\n"
            finally:
                hub.unsubscribe(sub)

        resp = Response(stream(), mimetype="text/event-stream")
        resp.call_on_close(lambda: hub.unsubscribe(sub))   # also when the body was never iterated (idempotent)
        resp.headers["Cache-Control"] = "no-store, no-transform"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    return bp
