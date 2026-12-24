"""Client-facing send/status endpoints (API token with scope, or logged-in session)."""
from __future__ import annotations

from flask import Blueprint, Response, g, jsonify, request

from ..jobs import JobError, JobService
from ..tokens import TokenService
from .admin import Services, abort_json, enforce_csrf, resolve_principal


def make_client_blueprint(services: Services, jobs: JobService) -> Blueprint:
    bp = Blueprint("v1_client", __name__)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.account is None:
            abort_json(401, "authentication required")

    def _allowed(scopes, device_id=None) -> bool:
        if g.auth_via == "session":
            return True
        return any(TokenService.allows(g.api_token, s, device_id) for s in scopes)

    def _brief(job):
        return {"id": job.id, "to_masked": jobs.masked_to(job), "state": job.state}

    @bp.post("/api/v1/messages")
    def send():
        if g.auth_via == "token" and "send" not in g.api_token.scopes:
            abort_json(403, "token lacks send scope")
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            abort_json(400, "JSON object body required")
        restrict = g.api_token.device_id if g.auth_via == "token" else None
        try:
            created_jobs, created = jobs.enqueue_ex(
                g.account, b.get("to"), b.get("text"), b.get("device_id"), b.get("sim"),
                request.headers.get("Idempotency-Key") or None, restrict_device_id=restrict)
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

    return bp
