"""Client-facing send/status endpoints (API token with scope, or logged-in session)."""
from __future__ import annotations

from typing import Optional

from flask import Blueprint, Response, g, jsonify, request

from ..devices import DeviceError, DeviceService
from ..jobs import MAX_RECIPIENTS, JobError, JobService
from ..messages import DELETE_DAYS, MAX_QUERY_CHARS, SEARCH_WINDOW_DAYS, MessageError, MessageService
from ..ratelimit import rate_limit
from ..tokens import TokenService
from ..webhooks import WebhookError, WebhookService
from .admin import Services, abort_json, enforce_csrf, forbid_admin, resolve_principal


def make_client_blueprint(services: Services, jobs: JobService,
                          messages: MessageService | None = None,
                          devsvc: DeviceService | None = None,
                          webhooks: WebhookService | None = None, mms=None) -> Blueprint:
    bp = Blueprint("v1_client", __name__)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()          # devices, messages, webhooks: user features. Admins manage the server only.

    def _allowed(scopes, device_id=None) -> bool:
        if g.auth_via == "session":
            return True
        return any(TokenService.allows(g.api_token, s, device_id) for s in scopes)

    def _brief(job):
        return {"id": job.id, "to_masked": jobs.masked_to(job), "state": job.state}

    # Task 71: the decrypt-heavy reads (each page decrypts up to 200 rows; contacts and q= scan) get a generous per-account
    # budget. The web app's SSE-driven refreshes and 5-60 s polls stay far below it.
    READ_RATE_PER_MIN = 600

    def _read_limit(name: str) -> None:
        rate_limit(services, f"{name}:acct:{g.account.id}", READ_RATE_PER_MIN, 60)

    @bp.post("/api/v1/messages")
    def send():
        b = request.get_json(silent=True)
        # Task 71 (L7): SEND_RATE_PER_MIN counts recipients (messages), not requests: a request to 20 numbers takes 20
        n = len(b["to"]) if isinstance(b, dict) and isinstance(b.get("to"), list) else 1
        n = max(1, min(n, MAX_RECIPIENTS))
        per_min = services.settings.send_rate_per_min
        rate_limit(services, f"send:acct:{g.account.id}", per_min, 60, cost=max(1, min(n, per_min)))
        if g.auth_via == "token" and "send" not in g.api_token.scopes:
            abort_json(403, "token lacks send scope")
        if not isinstance(b, dict):
            abort_json(400, "JSON object body required")
        restrict = g.api_token.device_id if g.auth_via == "token" else None
        if b.get("attachments"):        # MMS: carriers block bulk MMS, so on top of the per-minute send limit
            per_h = services.settings.mms_send_rate_per_hour
            rate_limit(services, f"mmssend:acct:{g.account.id}", per_h, 3600, cost=max(1, min(n, per_h)))
        try:
            created_jobs, created = jobs.enqueue_ex(
                g.account, b.get("to"), b.get("text"), b.get("device_id"), b.get("sim"),
                request.headers.get("Idempotency-Key") or None, restrict_device_id=restrict,
                attachments=b.get("attachments"), subject=b.get("subject"))
        except JobError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return jsonify(jobs=[_brief(j) for j in created_jobs]), (202 if created else 200)

    @bp.get("/api/v1/messages/<job_id>")
    def status(job_id):
        job = services.repos.jobs.get(job_id)
        if job is None or job.account_id != g.account.id or not _allowed(("read", "send"), job.device_id):
            return jsonify(error="not_found"), 404
        return jsonify(id=job.id, state=job.state, to_masked=jobs.masked_to(job),
                       device_id=job.device_id, sim_subscription_id=job.sim_subscription_id,
                       failure_reason=job.failure_reason,
                       segments={"total": job.segments_total, "sent": job.segments_sent,
                                 "delivered": job.segments_delivered, "failed": job.segments_failed},
                       created_ts=job.created_ts, updated_ts=job.updated_ts)

    if devsvc is not None:
        _register_devices(bp, services, devsvc, _allowed)

    if webhooks is not None:
        _register_webhooks(bp, services, webhooks, _allowed)

    if messages is None:
        return bp

    def _read_scope() -> Optional[str]:
        """Returns the device id a read is restricted to (None = whole account); 403 if no read."""
        if g.auth_via == "session":
            return None
        if "read" not in g.api_token.scopes:
            abort_json(403, "token lacks read scope")
        return g.api_token.device_id

    def _pub(m, atts=None):
        d = {"id": m.id, "device_id": m.device_id, "direction": m.direction, "starred": m.starred,
             "address": m.address, "body": m.body,
             "sim_subscription_id": m.sim_subscription_id, "ts_ms": m.ts_ms}
        if m.job_id is not None:        # a gateway-sent job shown as an outbound entry (Task 53)
            d.update(job_id=m.job_id, state=m.state, failure_reason=m.failure_reason,
                     segments_total=m.segments_total, segments_sent=m.segments_sent,
                     segments_delivered=m.segments_delivered, segments_failed=m.segments_failed,
                     updated_ts=m.updated_ts)
        if m.kind == "mms":             # MMS entries only (an entry without "kind" is an SMS): metadata, never bytes
            d.update(kind="mms", subject=m.subject, attachments=(atts or {}).get(m.job_id or m.id, []))
            if m.participants:
                d["participants"] = list(m.participants)
        return d

    def _pubs(entries):
        atts = mms.attachments_for(entries) if mms is not None else {}
        return [_pub(m, atts) for m in entries]

    @bp.get("/api/v1/messages")
    def list_messages():
        restrict = _read_scope()
        _read_limit("msglist")
        device_id = request.args.get("device_id") or None
        if device_id and restrict and device_id != restrict:
            abort_json(403, "token_device_restricted")
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            abort_json(400, "limit must be an integer")
        try:
            msgs, nxt = messages.list_messages(
                g.account.id, conversation=request.args.get("conversation") or None,
                device_id=restrict or device_id, after=request.args.get("after") or None,
                limit=limit, order=request.args.get("order") or "asc")
        except MessageError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return jsonify(messages=_pubs(msgs), next_cursor=nxt)

    @bp.delete("/api/v1/messages/<entry_id>")
    def delete_message(entry_id):
        """Task 55: removes one message/job entry from the gateway (never from the phone). Browser session only."""
        if g.auth_via != "session":
            abort_json(403, "session_required")
        rate_limit(services, f"msgdel:acct:{g.account.id}", 600, 60)
        b = request.get_json(silent=True)
        if not isinstance(b, dict) or b.get("confirm") != "delete":
            return jsonify(error="confirmation_required", detail='send {"confirm": "delete"} to confirm'), 422
        try:
            info = messages.delete(g.account.id, entry_id)
        except MessageError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        services.audit.record(g.account.id, "message.delete", info["kind"], info["id"], f"device={info['device_id']}")
        return jsonify(ok=True)

    def _session_only():
        if g.auth_via != "session":
            abort_json(403, "session_required")

    @bp.put("/api/v1/messages/<entry_id>/star")
    @bp.delete("/api/v1/messages/<entry_id>/star", endpoint="unstar_message")
    def star_message(entry_id):
        """Task 56: star / unstar one entry (idempotent). Browser session only."""
        _session_only()
        rate_limit(services, f"msgstar:acct:{g.account.id}", 120, 60)
        on = request.method == "PUT"
        try:
            info = messages.set_star(g.account.id, entry_id, on)
        except MessageError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        services.audit.record(g.account.id, "message.star" if on else "message.unstar", info["kind"], info["id"],
                              f"device={info['device_id']}")
        return jsonify(ok=True, starred=on)

    def _address(b):
        a = b.get("address") if isinstance(b, dict) else None
        if not isinstance(a, str) or not a.strip():
            abort_json(400, "bad_address")
        return a

    @bp.post("/api/v1/conversations/read")
    def conversation_read():
        """Task 56: marks the conversation read (server-side per account). Browser session only."""
        _session_only()
        rate_limit(services, f"convread:acct:{g.account.id}", 120, 60)
        try:
            info = messages.mark_read(g.account.id, _address(request.get_json(silent=True)))
        except MessageError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return jsonify(ok=True, unread=0)

    @bp.post("/api/v1/conversations/delete")
    def conversation_delete():
        """Task 56: bulk delete from the gateway only (never from the phone); starred entries are kept. Browser session only."""
        _session_only()
        b = request.get_json(silent=True)
        # a count preview (dry run) is read-only and cheap: its own, larger bucket, so previews never eat the delete allowance
        if isinstance(b, dict) and b.get("dry_run") is True:
            rate_limit(services, f"convdry:acct:{g.account.id}", 300, 60)
        else:
            rate_limit(services, f"convdel:acct:{g.account.id}", 120, 60)
        addr = _address(b)
        scope = b.get("scope")
        if scope not in ("all", "older_than_days"):
            return jsonify(error="bad_scope", detail='scope is "all" or "older_than_days"'), 422
        days = None
        if scope == "older_than_days":
            days = b.get("days")
            if isinstance(days, bool) or not isinstance(days, int) or days not in DELETE_DAYS:
                return jsonify(error="bad_days", detail=f"days must be one of {list(DELETE_DAYS)}"), 422
        dry = b.get("dry_run", False)
        if not isinstance(dry, bool):
            return jsonify(error="bad_dry_run"), 422
        if not dry and b.get("confirm") != "delete":
            return jsonify(error="confirmation_required", detail='send {"confirm": "delete"} to confirm'), 422
        try:
            res = messages.delete_conversation(g.account.id, addr, days, dry)
        except MessageError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        if not dry:
            services.audit.record(g.account.id, "conversation.delete", "conversation", res["key"],
                                  f"scope={scope} days={days} deleted={res['deleted']} kept_starred={res['kept_starred']}")
        return jsonify(ok=True, dry_run=dry, deleted=res["deleted"], kept_starred=res["kept_starred"],
                       skipped_active=res["skipped_active"])

    @bp.get("/api/v1/conversations")
    def conversations():
        restrict = _read_scope()
        _read_limit("convlist")
        convs, truncated = messages.conversations(g.account.id, restrict)
        return jsonify(conversations=convs, truncated=truncated)

    @bp.get("/api/v1/search")
    def search():
        restrict = _read_scope()
        q = (request.args.get("q") or "").strip()
        if not q:
            abort_json(400, "q required")
        if len(q) > MAX_QUERY_CHARS:
            abort_json(400, f"q too long (max {MAX_QUERY_CHARS})")
        rate_limit(services, f"search:acct:{g.account.id}", 30, 60)     # decrypts up to 10000 rows per call
        res, truncated, skipped = messages.search(g.account.id, q, restrict)
        return jsonify(results=_pubs(res), window_days=SEARCH_WINDOW_DAYS,
                       truncated=truncated, skipped=skipped)

    @bp.post("/api/v1/devices/<device_id>/resync")
    def resync(device_id):
        if g.auth_via == "token" and "send" not in g.api_token.scopes:
            abort_json(403, "token lacks send scope")
        d = services.repos.devices.get(device_id)
        if d is None or d.account_id != g.account.id or not _allowed(("send",), d.id):
            return jsonify(error="not_found"), 404
        rate_limit(services, f"resync:dev:{d.id}", 10, 60)         # each call wakes the phone over FCM
        if not messages.push_configured():
            return jsonify(error="push_unavailable"), 503
        res = messages.resync(d)
        if res.status == "ok":
            return jsonify(status="ringing"), 202
        if res.status == "not_configured":
            return jsonify(error="push_unavailable"), 503
        if res.status in ("invalid", "unregistered"):
            return jsonify(error="device_not_pushable", detail=res.detail or res.status), 409
        return jsonify(error="push_failed"), 502

    return bp


def _register_devices(bp: Blueprint, services: Services, devsvc: DeviceService, allowed) -> None:
    def _need(scope: str) -> None:
        if g.auth_via == "token" and scope not in g.api_token.scopes:
            abort_json(403, f"token lacks {scope} scope")

    def _mine(device_id: str):
        d = services.repos.devices.get(device_id)
        if d is None or d.account_id != g.account.id or not allowed(("send",), d.id):
            abort_json(404, "not_found")
        return d

    @bp.get("/api/v1/devices")
    def list_devices():
        _need("read")
        restrict = g.api_token.device_id if g.auth_via == "token" else None
        devs = [d for d in services.repos.devices.list_for_account(g.account.id)
                if restrict is None or d.id == restrict]
        return jsonify(devices=[devsvc.view(d, g.account.default_device_id) for d in devs])

    @bp.post("/api/v1/devices/<device_id>/probe")
    def probe(device_id):
        _need("send")
        d = _mine(device_id)
        rate_limit(services, f"probe:dev:{d.id}", 10, 60)          # each call wakes the phone over FCM
        if not devsvc.push_configured():
            return jsonify(error="push_unavailable"), 503
        res = devsvc.probe(d)
        if res.status == "ok":
            return jsonify(status="probing"), 202
        if res.status == "not_configured":
            return jsonify(error="push_unavailable"), 503
        if res.status in ("invalid", "unregistered"):
            return jsonify(error="device_not_pushable", detail=res.detail or res.status), 409
        return jsonify(error="push_failed"), 502

    @bp.patch("/api/v1/devices/<device_id>")
    def patch_device(device_id):
        _need("send")
        d = _mine(device_id)
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            abort_json(400, "JSON object body required")
        if "default" in b and g.auth_via == "token" and g.api_token.device_id:
            abort_json(403, "token_device_restricted")
        try:
            devsvc.update(d, b)
        except DeviceError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return jsonify(devsvc.view(services.repos.devices.get(d.id),
                                   services.repos.accounts.get(g.account.id).default_device_id))

    @bp.delete("/api/v1/devices/<device_id>/alerts/<kind>")
    def dismiss_alert(device_id, kind):
        """Task 74b: the owner dismisses a device alert (number_conflict). 200 also when it was already dismissed."""
        _need("send")
        d = _mine(device_id)
        try:
            cleared = devsvc.dismiss_alert(d, kind)
        except DeviceError as e:
            return jsonify(error=e.code), e.status
        return jsonify(ok=True, cleared=cleared)

    @bp.put("/api/v1/account/default-device")
    def default_device():
        _need("send")
        if g.auth_via == "token" and g.api_token.device_id:
            abort_json(403, "token_device_restricted")
        b = request.get_json(silent=True)
        if not isinstance(b, dict) or "device_id" not in b or not (
                b["device_id"] is None or isinstance(b["device_id"], str)):
            abort_json(400, "{device_id: string|null} required")
        try:
            devsvc.set_default_device(g.account.id, b["device_id"])
        except DeviceError as e:
            return jsonify(error=e.code), e.status
        return jsonify(default_device_id=b["device_id"])

    @bp.delete("/api/v1/devices/<device_id>")
    def unpair(device_id):
        _need("send")
        d = _mine(device_id)
        b = request.get_json(silent=True)
        given = b.get("confirm") if isinstance(b, dict) else None
        given = given if given is not None else request.args.get("confirm")
        # a browser session must confirm; an API token may omit it (scripts predate the field) but a wrong value is refused
        if given != "remove" and (g.auth_via == "session" or given is not None):
            return jsonify(error="confirmation_required",
                           detail='send {"confirm": "remove"} (or ?confirm=remove) to confirm'), 422
        notified, reason = devsvc.remove(d)
        services.audit.record(g.account.id, "device.remove", "device", d.id,
                              "phone_notified=true" if notified else f"phone_notified=false reason={reason}")
        out = {"ok": True, "phone_notified": notified}
        if reason:
            out["reason"] = reason
        return jsonify(out)


def _register_webhooks(bp: Blueprint, services: Services, hooks: WebhookService, allowed) -> None:
    def _need(scope: str) -> Optional[str]:
        """403 unless the token has ``scope``; returns the device a token is restricted to."""
        if g.auth_via == "token":
            if scope not in g.api_token.scopes:
                abort_json(403, f"token lacks {scope} scope")
            return g.api_token.device_id
        return None

    def _mine(webhook_id: str, restrict: Optional[str]):
        w = services.repos.webhooks.get(webhook_id)
        if w is None or w.account_id != g.account.id or (restrict and w.device_id != restrict):
            abort_json(404, "not_found")
        return w

    def _body() -> dict:
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            abort_json(400, "JSON object body required")
        return b

    @bp.post("/api/v1/webhooks")
    def create_webhook():
        restrict = _need("send")
        try:
            w, secret = hooks.create(g.account, restrict, _body())
        except WebhookError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return jsonify(**hooks.view(w), secret=secret), 201     # the only time the secret is shown

    @bp.get("/api/v1/webhooks")
    def list_webhooks():
        restrict = _need("read")
        return jsonify(webhooks=[hooks.view(w) for w in
                                 services.repos.webhooks.list_for_account(g.account.id)
                                 if not restrict or w.device_id == restrict])

    @bp.patch("/api/v1/webhooks/<webhook_id>")
    def patch_webhook(webhook_id):
        restrict = _need("send")
        w = _mine(webhook_id, restrict)
        try:
            return jsonify(hooks.view(hooks.update(w, restrict, _body())))
        except WebhookError as e:
            return jsonify(error=e.code, detail=e.detail), e.status

    @bp.delete("/api/v1/webhooks/<webhook_id>")
    def delete_webhook(webhook_id):
        restrict = _need("send")
        services.repos.webhooks.delete(_mine(webhook_id, restrict).id)
        return jsonify(ok=True)

    @bp.get("/api/v1/webhooks/<webhook_id>/deliveries")
    def webhook_deliveries(webhook_id):
        restrict = _need("read")
        w = _mine(webhook_id, restrict)
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            abort_json(400, "limit must be an integer")
        limit = max(1, min(limit, 200))
        return jsonify(deliveries=[hooks.delivery_view(d) for d in
                                   services.repos.webhooks.list_deliveries(w.id, limit)])

    @bp.post("/api/v1/webhooks/<webhook_id>/test")
    def test_webhook(webhook_id):
        restrict = _need("send")
        w = _mine(webhook_id, restrict)
        rate_limit(services, f"hooktest:acct:{g.account.id}", 10, 60)   # an outbound request to a user-chosen host
        d = hooks.send_test(w)
        return jsonify(delivery_id=d.id), 202
