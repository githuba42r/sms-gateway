"""Pairing issue (logged-in user) and device registration endpoints."""
from __future__ import annotations

from flask import Blueprint, Response, g, jsonify, request

from ..deviceauth import require_device
from ..jobs import JobError, JobService

from ..pairing import PairingError
from .admin import Services, abort_json, enforce_csrf, resolve_principal


def make_device_blueprint(services: Services, jobs: JobService | None = None) -> Blueprint:
    bp = Blueprint("v1_device", __name__)

    @bp.post("/api/v1/devices/pair")
    def pair():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        qr = services.pairing.issue(g.account.id)
        return jsonify(token=qr.token, code=qr.code, payload_json=qr.payload_json,
                       expires=qr.expires)

    @bp.post("/api/v1/device/register")
    def register():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="JSON object body required"), 400
        try:
            reg = services.pairing.register(body)
        except PairingError as e:
            return jsonify(error=str(e)), e.status
        return jsonify(device_id=reg.device_id, device_auth=reg.device_auth,
                       push_key_b64=reg.push_key_b64), 201

    if jobs is not None:
        auth = require_device(services.device_auth, services.now)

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
                j = jobs.report(g.device, job_id, b.get("state"), b.get("segments"), b.get("reason"))
            except JobError as e:
                return jsonify(error=e.code, detail=e.detail), e.status
            return jsonify(id=j.id, state=j.state)

    return bp
