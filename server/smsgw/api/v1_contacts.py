"""Synced contacts: device upload (signed), owner read/search/ring/forget (session or token).

Contacts are PRIVATE: administrators get 403 on every user route here, no admin view reads them, and responses are
``Cache-Control: no-store``."""
from __future__ import annotations

import hashlib
import json

from flask import Blueprint, Response, g, jsonify, request

from ..contacts import (DEFAULT_LIMIT, MAX_BODY_BYTES, PAGES_PER_HOUR, RING_PER_HOUR, UPLOADS_PER_HOUR,
                        ContactError, ContactService)
from ..contactbook import RESULTS_MAX, WRITES_PER_HOUR, ContactBook
from ..deviceauth import failure_limiter, require_device
from ..ratelimit import rate_limit
from ..tokens import TokenService
from .admin import Services, abort_json, enforce_csrf, forbid_admin, resolve_principal


def make_contacts_device_blueprint(services: Services, contacts: ContactService, book: ContactBook = None) -> Blueprint:
    bp = Blueprint("v1_contacts_device", __name__)
    auth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

    @bp.before_request
    def _limit_size():
        request.max_content_length = MAX_BODY_BYTES      # refuses an oversized body while it is being read

    @bp.errorhandler(413)
    def _too_big(_e):
        return jsonify(error="payload_too_large", detail=f"max {MAX_BODY_BYTES} bytes"), 413

    @bp.post("/api/v1/device/contacts")
    @auth
    def upload():
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            return jsonify(error="JSON object body required"), 400
        seq = b.get("seq")
        rate_limit(services, f"contacts:pages:dev:{g.device.id}", PAGES_PER_HOUR, 3600)
        if seq == 0 and not isinstance(seq, bool):
            rate_limit(services, f"contacts:upload:dev:{g.device.id}", UPLOADS_PER_HOUR, 3600)
        try:
            return jsonify(contacts.upload(g.device, b))
        except ContactError as e:
            return jsonify(error=e.code, detail=e.detail), e.status

    if book is not None:
        @bp.get("/api/v1/device/contacts/changes")
        @auth
        def changes():
            """Task 58: the web edits waiting for this phone (re-offered until a result arrives)."""
            rate_limit(services, f"contacts:changes:dev:{g.device.id}", PAGES_PER_HOUR, 3600)
            try:
                limit = int(request.args.get("limit", 100))
                cursor = int(request.args.get("cursor", 0) or 0)
            except ValueError:
                return jsonify(error="bad_request", detail="limit and cursor must be integers"), 400
            resp = jsonify(book.offer(g.device, max(cursor, 0), limit))
            resp.headers["Cache-Control"] = "no-store"
            return resp

        @bp.post("/api/v1/device/contacts/changes/result")
        @auth
        def changes_result():
            rate_limit(services, f"contacts:changes:dev:{g.device.id}", PAGES_PER_HOUR, 3600)
            b = request.get_json(silent=True)
            if not isinstance(b, dict):
                return jsonify(error="JSON object body required"), 400
            try:
                return jsonify(book.record(g.device, b.get("results")))
            except ContactError as e:
                return jsonify(error=e.code, detail=e.detail), e.status

    return bp


def make_contacts_blueprint(services: Services, contacts: ContactService, book: ContactBook = None) -> Blueprint:
    bp = Blueprint("v1_contacts", __name__)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()

    def _need(scope: str):
        """403 unless a token has ``scope``; returns the device a token is restricted to (None = whole account)."""
        if g.auth_via == "token":
            if scope not in g.api_token.scopes:
                abort_json(403, f"token lacks {scope} scope")
            return g.api_token.device_id
        return None

    def _mine(device_id: str, restrict, scope: str):
        d = services.repos.devices.get(device_id)
        if d is None or d.account_id != g.account.id:
            abort_json(404, "not_found")
        if g.auth_via == "token" and not TokenService.allows(g.api_token, scope, d.id):
            abort_json(404, "not_found")
        return d

    def _nostore(resp: Response) -> Response:
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.get("/api/v1/contacts")
    def list_contacts():
        restrict = _need("read")
        # Task 71: decrypts O(N) per page and q= scans the book: a generous per-account budget (far above the web's use)
        rate_limit(services, f"contactlist:acct:{g.account.id}", 600, 60)
        device_id = request.args.get("device_id") or None
        if device_id:
            if restrict and device_id != restrict:
                abort_json(403, "token_device_restricted")
            _mine(device_id, restrict, "read")
        scope_dev = restrict or device_id
        inc = request.args.get("include_invalid") in ("1", "true")
        q = (request.args.get("q") or "").strip()
        if "q" in request.args and not q:
            abort_json(400, "q must not be empty")
        if len(q) > 100:
            abort_json(400, "q too long (max 100)")
        try:
            limit = int(request.args.get("limit", DEFAULT_LIMIT))
        except ValueError:
            abort_json(400, "limit must be an integer")
        after = request.args.get("cursor") or None
        try:
            if q:
                res, nxt = book.search(g.account.id, q, device_id=scope_dev, include_invalid=inc), None
            else:
                res, nxt = book.list(g.account.id, device_id=scope_dev, after=after, limit=limit, include_invalid=inc)
        except ContactError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        body = {"contacts": res, "synced": contacts.synced(g.account.id, scope_dev), "next_cursor": nxt}
        # the merged view (snapshots + web edits + their state) has no cheap version stamp: the ETag is the body's hash
        etag = '"' + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:32] + '"'
        if request.headers.get("If-None-Match") == etag:
            r = Response(status=304)
            r.headers["ETag"] = etag
            return _nostore(r)
        r = jsonify(body)
        r.headers["ETag"] = etag
        return _nostore(r)

    # ---- Task 58: web-side add / edit / delete (session only, CSRF-protected, rate-limited) ----
    def _write_gate():
        _session_only()
        rate_limit(services, f"contacts:write:acct:{g.account.id}", WRITES_PER_HOUR, 3600)

    @bp.post("/api/v1/contacts")
    def create_contact():
        _write_gate()
        try:
            c, warnings = book.create(g.account.id, request.get_json(silent=True))
        except ContactError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return _nostore(jsonify(contact=c, warnings=warnings)), 201

    @bp.put("/api/v1/contacts/<contact_id>")
    def update_contact(contact_id):
        _write_gate()
        try:
            c, warnings = book.update(g.account.id, contact_id, request.get_json(silent=True))
        except ContactError as e:
            return jsonify(error=e.code, detail=e.detail), e.status
        return _nostore(jsonify(contact=c, warnings=warnings))

    @bp.delete("/api/v1/contacts/<contact_id>")
    def delete_contact(contact_id):
        _write_gate()
        b = request.get_json(silent=True)
        v = b.get("confirm") if isinstance(b, dict) else None
        if (v if v is not None else request.args.get("confirm")) != "delete":
            return jsonify(error="confirmation_required",
                           detail='send {"confirm": "delete"} (or ?confirm=delete) to confirm'), 422
        try:
            return _nostore(jsonify(book.delete(g.account.id, contact_id)))
        except ContactError as e:
            return jsonify(error=e.code, detail=e.detail), e.status

    @bp.post("/api/v1/devices/<device_id>/contacts/sync")
    def ring(device_id):
        restrict = _need("send")
        d = _mine(device_id, restrict, "send")
        if not contacts.push_configured():
            return jsonify(error="push_unavailable"), 503
        rate_limit(services, f"contacts:ring:dev:{d.id}", RING_PER_HOUR, 3600)
        res = contacts.ring(d)
        if res.status == "ok":
            return jsonify(status="ringing"), 202
        if res.status == "not_configured":
            return jsonify(error="push_unavailable"), 503
        if res.status in ("invalid", "unregistered"):
            return jsonify(error="device_not_pushable", detail=res.detail or res.status), 409
        return jsonify(error="push_failed"), 502

    def _confirmed() -> bool:
        b = request.get_json(silent=True)
        v = b.get("confirm") if isinstance(b, dict) else None
        return (v if v is not None else request.args.get("confirm")) == "forget"

    def _session_only():
        if g.auth_via != "session":
            abort_json(401, "authentication required")

    def _need_confirmation():
        return jsonify(error="confirmation_required",
                       detail='send {"confirm": "forget"} (or ?confirm=forget) to confirm'), 422

    @bp.delete("/api/v1/devices/<device_id>/contacts")
    def forget_device(device_id):
        _session_only()
        d = _mine(device_id, None, "send")
        if not _confirmed():
            return _need_confirmation()
        n = contacts.forget_device(d, g.account.id)
        book.forget_device(d.id)
        return _nostore(jsonify(ok=True, deleted=n))

    @bp.delete("/api/v1/contacts")
    def forget_all():
        _session_only()
        if not _confirmed():
            return _need_confirmation()
        devs, n = contacts.forget_all(g.account.id)
        book.forget_all(g.account.id)
        return _nostore(jsonify(ok=True, deleted=n, devices=devs))

    return bp
