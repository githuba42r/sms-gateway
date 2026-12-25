"""Pairing issue (logged-in user) and device registration endpoints."""
from __future__ import annotations

from flask import Blueprint, Response, g, jsonify, request

from ..accountdisplay import account_display
from ..deviceauth import failure_limiter, require_device
from ..devices import DeviceError, DeviceService
from ..jobs import JobError, JobService
from ..messages import MAX_BATCH, InboundItem, MessageError, MessageService

from ..pairing import NUMBER_ELSEWHERE_MESSAGE, NumberRegisteredElsewhere, PairingError, normalize_code, sha256_hex

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
from ..ratelimit import client_key, rate_limit
from .admin import Services, abort_json, enforce_csrf, forbid_admin, resolve_principal


def make_device_blueprint(services: Services, jobs: JobService | None = None,
                          messages: MessageService | None = None,
                          devsvc: DeviceService | None = None) -> Blueprint:
    bp = Blueprint("v1_device", __name__)

    @bp.post("/api/v1/devices/pair")
    def pair():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        forbid_admin()
        rate_limit(services, f"pair:acct:{g.account.id}", 10, 60)
        qr = services.pairing.issue(g.account.id)
        # qr_text (Task 48) is what the web QR encodes: only https://<host>/pair#code=<CODE>. payload_json stays for
        # older clients; pairing_id (not a secret: it cannot pair anything) matches the live device.paired event.
        return jsonify(token=qr.token, code=qr.code, payload_json=qr.payload_json,
                       expires=qr.expires, qr_text=qr.qr_text, pairing_id=qr.pairing_id,
                       server_url=services.settings.public_url.rstrip("/"))

    @bp.get("/api/v1/pairing/<pairing_id>")
    def pairing_status(pairing_id: str):
        """Task 50: the pairing panel polls this every 3 s while its code is pending, so success shows even when the
        live stream does not get through a proxy. Owner only (404 otherwise), no secrets, never cached."""
        resolve_principal(services)
        if g.account is None or g.auth_via != "session":
            abort_json(401, "authentication required")
        forbid_admin()
        rate_limit(services, f"pairstatus:acct:{g.account.id}", 120, 60)
        out = services.pairing.status(g.account.id, pairing_id) if services.pairing is not None else None
        if out is None:
            abort_json(404, "not found")
        resp = jsonify(out)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.get("/api/v1/device/bootstrap")
    def bootstrap():
        """Public: the non-secret half of the pairing QR, so an app can pair with host + one-time code."""
        rate_limit(services, f"bootstrap:ip:{client_key()}", 60, 3600)
        if services.pairing is None:
            return jsonify(error="not_ready"), 503
        resp = jsonify(services.pairing.public_payload())
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.post("/api/v1/device/register")
    def register():
        rate_limit(services, f"register:ip:{client_key()}", 10, 60)
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            proof = body.get("token") or body.get("code")
            if isinstance(proof, str) and proof.strip():
                rate_limit(services, "register:proof:" + sha256_hex(normalize_code(proof.strip()))[:32],
                           10, 900)
        if not isinstance(body, dict):
            return jsonify(error="JSON object body required"), 400
        try:
            reg = services.pairing.register(body)
        except NumberRegisteredElsewhere as e:
            return jsonify(error="number_registered_elsewhere", message=NUMBER_ELSEWHERE_MESSAGE), e.status
        except PairingError as e:
            return jsonify(error=str(e)), e.status
        acct = services.repos.accounts.get(reg.account_id)
        if reg.repaired:
            services.audit.record(reg.account_id, "device.repair", "device", reg.device_id)
        out = dict(device_id=reg.device_id, device_auth=reg.device_auth, push_key_b64=reg.push_key_b64,
                   account={"display": account_display(acct)} if acct else None)
        if reg.repaired:
            out["repaired"] = True
        return jsonify(out), 201

    if jobs is not None:
        auth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

        @bp.post("/api/v1/device/jobs/pull")
        @auth
        def pull():
            m = jobs.pull(g.device)
            if m is None:
                return Response(status=204)
            return Response(m.body, mimetype="application/json",
                            headers={"X-Manifest-Signature": m.signature})

        @bp.post("/api/v1/device/jobs/<job_id>/report")
        @auth
        def report(job_id):
            b = request.get_json(silent=True)
            if not isinstance(b, dict):
                return jsonify(error="JSON object body required"), 400
            try:
                j = jobs.report(g.device, job_id, b.get("state"), b.get("segments"), b.get("reason"),
                                b.get("mms_message_id"))
            except JobError as e:
                return jsonify(error=e.code, detail=e.detail), e.status
            return jsonify(id=j.id, state=j.state)

    if messages is not None:
        mauth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

        @bp.before_request
        def _upload_cap():
            # 100 messages of 5000 characters, JSON-escaped (a non-BMP character is 12 bytes as \uXXXX\uXXXX)
            if request.path == "/api/v1/device/messages":
                request.max_content_length = MAX_UPLOAD_BYTES

        @bp.post("/api/v1/device/messages")
        @mauth
        def ingest():
            b = request.get_json(silent=True)
            raw = b.get("messages") if isinstance(b, dict) else None
            if not isinstance(raw, list) or not all(isinstance(m, dict) for m in raw):
                return jsonify(error="bad_request", detail="{messages:[...]} required"), 400
            if len(raw) > MAX_BATCH:
                return jsonify(error="too_many_messages", detail=f"max {MAX_BATCH}"), 422
            items = [InboundItem(m.get("device_msg_id"), m.get("direction"), m.get("address"),
                                 m.get("body"), m.get("sim_subscription_id"), m.get("ts_ms"),
                                 kind=m.get("kind") or "sms", subject=m.get("subject"), participants=m.get("participants"),
                                 mms_message_id=m.get("mms_message_id"), parts=m.get("parts"))
                     for m in raw]
            try:
                res = messages.ingest(g.device, items)
            except MessageError as e:
                return jsonify(error=e.code, detail=e.detail), e.status
            out = dict(stored=res.stored, duplicates=res.duplicates, matched=res.matched,
                       acked=[i.device_msg_id for i in items])
            if res.parts_needed is not None:       # MMS items in the batch: the part ordinals the server still needs
                out["parts_needed"] = res.parts_needed
            return jsonify(out)

        @bp.get("/api/v1/device/sync-cursor")
        @mauth
        def sync_cursor():
            return jsonify(max_ts_ms=messages.sync_cursor(g.device))

    if devsvc is not None:
        dauth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

        @bp.post("/api/v1/device/heartbeat")
        @dauth
        def heartbeat():
            b = request.get_json(silent=True)
            if not isinstance(b, dict):
                return jsonify(error="JSON object body required"), 400
            try:
                return jsonify(devsvc.heartbeat(g.device, b))
            except DeviceError as e:
                return jsonify(error=e.code, detail=e.detail), e.status

        @bp.get("/api/v1/device/account")
        @dauth
        def device_account():
            """The device's OWN owner (unmasked: this is the owner's data on the owner's phone). No role, no secrets."""
            rate_limit(services, f"devacct:dev:{g.device.id}", 120, 60)
            acct = services.repos.accounts.get(g.device.account_id)
            if acct is None or acct.role == "admin":      # unreachable: DeviceAuth needs an active owner; admins own no devices
                return jsonify(error="device authentication failed"), 401
            resp = jsonify(account_id=acct.id, email=acct.email or None, username=acct.username,
                           display=account_display(acct))
            resp.headers["Cache-Control"] = "no-store"
            return resp

        # Repair path: the ONLY device route that also accepts an `unregistered` device (see deviceauth).
        rauth = require_device(services.device_auth, services.now, allow_unregistered=True,
                              on_failure=failure_limiter(services))

        @bp.put("/api/v1/device/fcm-token")
        @rauth
        def put_fcm_token():
            rate_limit(services, f"fcmtoken:dev:{g.device.id}", 10, 3600)
            b = request.get_json(silent=True)
            if not isinstance(b, dict):
                return jsonify(error="JSON object body required"), 400
            try:
                changed, restored, dev = devsvc.update_fcm_token(g.device, b.get("fcm_token"))
            except DeviceError as e:
                if e.status == 401:      # blocked/unpaired while the request was in flight: same reply as the auth failure
                    return jsonify(error="device authentication failed"), 401
                return jsonify(error=e.code, detail=e.detail), e.status
            if changed or restored:
                services.audit.record(g.device.account_id, "device.fcm_token.update", "device", dev.id,
                                      f"changed={'true' if changed else 'false'}"
                                      + (" restored=true" if restored else ""))
            return jsonify(ok=True, status=devsvc.status(dev, services.now()))

    return bp
