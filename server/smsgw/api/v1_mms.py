"""MMS attachment endpoints (docs/api.md "MMS"): web uploads, owner downloads, the phone's attachment GET and part PUT.

Bodies are raw bytes, never base64 JSON. Exactly two routes raise the app-wide 1 MiB request cap, each to its own limit,
checked from Content-Length before anything is read and enforced while the body streams (werkzeug's limited stream):
POST /api/v1/attachments (MMS_MAX_ATTACHMENT_BYTES) and PUT /api/v1/device/messages/{id}/parts/{ordinal}
(MMS_MAX_PART_BYTES). Attachment downloads carry the exact headers of ``mms.serving_headers``; the hook registered below
runs after the web blueprint's security-header hook (Flask runs app after_request hooks last-registered first, and this
blueprint is registered before the web one) so nothing overwrites them.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import unquote

from flask import Blueprint, Response, g, jsonify, request

from ..deviceauth import failure_limiter, require_device
from ..mms import MmsError, MmsService, serving_headers
from ..ratelimit import rate_limit
from .admin import Services, abort_json, enforce_csrf, forbid_admin, resolve_principal

_UPLOAD = "/api/v1/attachments"
_PART = re.compile(r"^/api/v1/device/messages/[^/]+/parts/\d+$")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CLIENT_GET_PER_MIN = 600        # thumbnails of a long thread load lazily, one request each


def _err(e: MmsError):
    return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status


def make_mms_blueprint(services: Services, mms: MmsService) -> Blueprint:
    bp = Blueprint("v1_mms", __name__)
    st = services.settings

    def _cap() -> Optional[int]:
        if request.path == _UPLOAD and request.method == "POST":
            return st.mms_max_attachment_bytes
        if request.method == "PUT" and _PART.match(request.path):
            return st.mms_max_part_bytes
        return None

    @bp.before_request
    def _body_cap():
        cap = _cap()
        if cap is None:
            return None
        if request.content_length is not None and request.content_length > cap:     # refused before reading a byte
            return jsonify(error="payload_too_large", detail=f"max {cap} bytes"), 413
        # A chunked body (no Content-Length) is read through werkzeug's limited stream, which stops at the limit without
        # an error; one byte of headroom tells a body of exactly ``cap`` bytes from a longer one. Memory stays bounded.
        request.max_content_length = cap + 1
        if request.content_length is None and len(request.get_data()) > cap:
            return jsonify(error="payload_too_large", detail=f"max {cap} bytes"), 413
        return None

    @bp.errorhandler(413)
    def _too_large(_e):
        return jsonify(error="payload_too_large", detail=f"max {_cap() or 0} bytes"), 413

    @bp.record_once
    def _headers(state):
        @state.app.after_request
        def _attachment_headers(resp):
            h = g.get("_mms_headers")
            if h:
                for k, v in h.items():
                    resp.headers[k] = v
            return resp

    # ---- client (session or API token) ----
    def _client(scope: str) -> Optional[str]:
        """Authenticates a client call; returns the device a token is bound to (None = whole account)."""
        resolve_principal(services)
        enforce_csrf()
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()
        if g.auth_via == "token":
            if scope not in g.api_token.scopes:
                abort_json(403, f"token lacks {scope} scope")
            return g.api_token.device_id
        return None

    @bp.post("/api/v1/attachments")
    def upload():
        _client("send")
        rate_limit(services, f"attach:acct:{g.account.id}", 30, 60)
        raw = request.headers.get("X-Filename")
        name = unquote(raw, errors="replace")[:255] if raw else None
        data = request.get_data()
        try:
            out = mms.stage(g.account.id, request.headers.get("Content-Type"), name, data,
                            request.args.get("thumb_of") or None)
        except MmsError as e:
            return _err(e)
        return jsonify(out), 201

    @bp.delete("/api/v1/attachments/<id>")
    def delete_staged(id):  # noqa: A002  (the route parameter is {id}, docs/api.md)
        _client("send")
        rate_limit(services, f"attachdel:acct:{g.account.id}", 60, 60)
        try:
            mms.delete_staged(g.account.id, id)
        except MmsError as e:
            return _err(e)
        return jsonify(ok=True)

    @bp.get("/api/v1/attachments/<id>")
    def download(id):  # noqa: A002
        restrict = _client("read")
        rate_limit(services, f"attachget:acct:{g.account.id}", CLIENT_GET_PER_MIN, 60)
        got = mms.open_for_client(g.account.id, id, restrict, request.args.get("thumb") == "1")
        if got is None:
            return jsonify(error="not_found"), 404
        att, data, name = got
        return _send(data, att.content_type, name)

    def _send(data: bytes, ctype: str, name: Optional[str]):
        headers = serving_headers(ctype, name)
        status, body, size = 200, data, len(data)
        rng = request.headers.get("Range")
        if rng:
            m = _RANGE.match(rng.strip())
            start = end = None
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    n = int(m.group(2))
                    start, end = max(0, size - n), size - 1
            if start is None or start >= size or end < start:
                g._mms_headers = headers | {"Content-Range": f"bytes */{size}"}
                return Response(b"", status=416, headers=g._mms_headers)
            status, body = 206, data[start:end + 1]
            headers = headers | {"Content-Range": f"bytes {start}-{end}/{size}"}
        g._mms_headers = headers
        return Response(body, status=status, headers=headers)

    # ---- the phone (device signature) ----
    dauth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

    @bp.get("/api/v1/device/jobs/<job_id>/attachments/<attachment_id>")
    @dauth
    def device_attachment(job_id, attachment_id):
        rate_limit(services, f"devattach:dev:{g.device.id}", 60, 60)
        try:
            data = mms.device_download(g.device, job_id, attachment_id)
        except MmsError as e:
            return _err(e)
        return Response(data, status=200, headers={"Content-Type": "application/octet-stream",
                                                   "Cache-Control": "no-store"})

    @bp.put("/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>")
    @dauth
    def put_part(device_msg_id, ordinal):
        rate_limit(services, f"devpart:dev:{g.device.id}", 120, 60)
        try:
            return jsonify(mms.put_part(g.device, device_msg_id, ordinal, request.get_data()))
        except MmsError as e:
            return _err(e)

    @bp.put("/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>/missing")
    @dauth
    def part_missing(device_msg_id, ordinal):
        rate_limit(services, f"devpart:dev:{g.device.id}", 120, 60)
        try:
            return jsonify(mms.part_missing(g.device, device_msg_id, ordinal))
        except MmsError as e:
            return _err(e)

    return bp
