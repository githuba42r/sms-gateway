"""Admin console API: users, devices, overview, authentication settings, audit log.

Every route needs an administrator SESSION (CSRF-protected); user features are not reachable from here and the
responses carry metadata only (no message bodies, SIM numbers, webhook URLs/secrets, token values, pairing codes)."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, request

from ..adminops import AdminError, AdminOps
from ..authconfig import AuthSettingsError
from ..ratelimit import rate_limit
from ..useredits import UserEdits
from .admin import Services, enforce_csrf, require_admin_session, resolve_principal


def make_admin_console_blueprint(services: Services, ops: AdminOps, phoneauth=None) -> Blueprint:
    bp = Blueprint("v1_admin", __name__)
    audit = services.audit
    edits = UserEdits(services)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        require_admin_session()

    def _body() -> dict[str, Any]:
        b = request.get_json(silent=True)
        return b if isinstance(b, dict) else {}

    def _int(name: str, default: int) -> int:
        try:
            return int(request.args.get(name, default))
        except ValueError:
            return default

    def _err(e: AdminError):
        return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status

    @bp.get("/api/v1/admin/overview")
    def overview():
        return jsonify(ops.overview())

    @bp.get("/api/v1/admin/setup-status")
    def setup_status():
        return jsonify(ops.setup_status())

    @bp.get("/api/v1/admin/users")
    def users():
        try:
            return jsonify(ops.list_users(type=request.args.get("type"), status=request.args.get("status") or None,
                                          q=request.args.get("q"), page=_int("page", 1),
                                          page_size=_int("page_size", 50)))
        except AdminError as e:
            return _err(e)

    @bp.get("/api/v1/admin/users/<account_id>")
    def user_detail(account_id):
        d = ops.detail(account_id)
        return (jsonify(d), 200) if d else (jsonify(error="not_found"), 404)

    def _denied(kind: str, name: str, target_id: str, e: AdminError) -> None:
        """A refused destructive attempt is audited too (reason code only: never the typed confirmation)."""
        if e.code != "not_found":
            audit.record(g.account.id, f"{kind}.{name}.denied", kind, target_id, f"reason={e.code}")

    def _user_action(name, fn):
        # success is audited by AdminOps in the same transaction as the change
        try:
            fn()
        except AdminError as e:
            _denied("user", name, request.view_args["account_id"], e)
            return _err(e)
        return jsonify(ok=True)

    @bp.post("/api/v1/admin/users/<account_id>/block")
    def block_user(account_id):
        return _user_action("block", lambda: ops.block_user(g.account, account_id))

    @bp.post("/api/v1/admin/users/<account_id>/unblock")
    def unblock_user(account_id):
        return _user_action("unblock", lambda: ops.unblock_user(g.account, account_id))

    @bp.delete("/api/v1/admin/users/<account_id>")
    def delete_user(account_id):
        return _user_action("delete", lambda: ops.delete_user(g.account, account_id, _body().get("confirm")))

    # ---- edits of another account (administrators included, never yourself): useredits.py ----
    # Applied at once, no confirmation by email (owner ruling 2026-12-27); only a new email address waits for its verification link.
    def _edit(name, fn):
        """Rate-limited per administrator; success is audited by UserEdits (field names only), a refusal here."""
        rate_limit(services, f"useredit:acct:{g.account.id}", 30, 60)
        try:
            out = fn()
        except AdminError as e:
            _denied("user", name, request.view_args["account_id"], e)
            return _err(e)
        return jsonify(out if isinstance(out, dict) else {"ok": True})

    @bp.put("/api/v1/admin/users/<account_id>/profile")
    def user_profile(account_id):
        return _edit("profile_update", lambda: {"ok": True, **edits.update_profile(g.account, account_id, _body())})

    @bp.post("/api/v1/admin/users/<account_id>/password")
    def user_password(account_id):
        return _edit("password_set", lambda: edits.set_password(g.account, account_id, _body()))

    @bp.delete("/api/v1/admin/users/<account_id>/totp")
    def user_totp_reset(account_id):
        return _edit("totp_reset", lambda: edits.reset_totp(g.account, account_id))

    @bp.get("/api/v1/admin/users/<account_id>/google")
    def user_google(account_id):
        try:
            return jsonify(edits.google_links(g.account, account_id))
        except AdminError as e:
            return _err(e)

    @bp.delete("/api/v1/admin/users/<account_id>/google/<link_id>")
    def user_google_unlink(account_id, link_id):
        return _edit("google_unlink", lambda: edits.google_unlink(g.account, account_id, link_id))

    def _device_action(name, fn):
        try:
            fn()
        except AdminError as e:
            _denied("device", name, request.view_args["device_id"], e)
            return _err(e)
        audit.record(g.account.id, f"device.{name}", "device", request.view_args["device_id"])
        return jsonify(ok=True)

    @bp.post("/api/v1/admin/devices/<device_id>/block")
    def block_device(device_id):
        return _device_action("block", lambda: ops.block_device(device_id))

    @bp.post("/api/v1/admin/devices/<device_id>/unblock")
    def unblock_device(device_id):
        return _device_action("unblock", lambda: ops.unblock_device(device_id))

    @bp.delete("/api/v1/admin/devices/<device_id>")
    def remove_device(device_id):
        return _device_action("remove", lambda: ops.remove_device(device_id, _body().get("confirm")))

    # ---- authentication settings ----
    def _describe() -> dict:
        d = services.auth.describe()
        if phoneauth is not None:
            # phone sign-in (spec §3.4): FCM must be configured; counts only, never who
            d["phone_signin_ready"] = bool(phoneauth.push_ready())
            d["phone_signin_counts"] = phoneauth.counts()
        return d

    @bp.get("/api/v1/admin/auth")
    def get_auth():
        return jsonify(_describe())

    @bp.put("/api/v1/admin/auth")
    def put_auth():
        body = request.get_json(silent=True)
        if (isinstance(body, dict) and body.get("phone_signin_enabled") is True and phoneauth is not None
                and not phoneauth.push_ready()):
            return jsonify(error="push_not_configured",
                           detail="phone sign-in needs push messaging (FCM): set it up under Settings, Push messaging"), 422
        from .web import firebase_sdk_available
        if isinstance(body, dict) and body.get("google_required") is True and not firebase_sdk_available():
            return jsonify(error="google_not_ready",
                           detail="Google sign-in must be enabled and configured (and its SDK vendored) before it can be required"), 422
        try:
            fields = services.auth.update(body)
        except AuthSettingsError as e:
            return jsonify(error=e.code, detail=e.detail), 422
        audit.record(g.account.id, "settings.auth.update", "settings", "auth", "fields=" + ",".join(fields))
        return jsonify(_describe())

    # ---- audit log ----
    @bp.get("/api/v1/admin/audit")
    def get_audit():
        limit = max(1, min(_int("limit", 200), 200))
        return jsonify(entries=audit.list(limit=limit, action=request.args.get("action") or None,
                                          actor_id=request.args.get("actor") or None,
                                          target_type=request.args.get("target_type") or None))

    return bp
