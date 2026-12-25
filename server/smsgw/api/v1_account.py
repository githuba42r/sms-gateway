"""Session-only account/admin JSON endpoints used by the web UI: API tokens and Firebase (FCM) setup."""
from __future__ import annotations

import base64
import json
from typing import Any

from flask import Blueprint, g, jsonify, request

from ..fcm import (CLIENT_OPTION_FIELDS, CLIENT_OPTIONS_KEY, SETTING_KEY, FcmProvider, ServiceAccountError,
                   client_options_complete, validate_service_account)
from ..keyproof import thumbprint
from ..ratelimit import rate_limit
from ..tokens import KINDS
from .admin import Services, abort_json, enforce_csrf, forbid_admin, require_admin_session, resolve_principal

STORED_TS_KEY = "fcm_service_account_stored_ts"
VALIDATE_TIMEOUT_S = 15.0       # bound on contacting Google when validating/re-initialising a key
_MAX_OPTION_LEN = 512
_MAX_SA_BYTES = 32 * 1024


def make_account_blueprint(services: Services, fcm: FcmProvider, token_source_factory) -> Blueprint:
    bp = Blueprint("v1_account", __name__)
    repos = services.repos

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":     # these endpoints manage credentials: never reachable by bearer token
            abort_json(401, "authentication required")
        if not request.path.startswith("/api/v1/admin/"):
            forbid_admin()          # API tokens are a user feature

    def _admin() -> None:
        require_admin_session()

    def _body() -> dict[str, Any]:
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            abort_json(400, "JSON object body required")
        return b

    # ---------------- API tokens ----------------
    def _tview(t) -> dict:
        v = {"id": t.id, "label": t.label, "scopes": list(t.scopes), "device_id": t.device_id,
             "revoked": t.revoked, "created_ts": t.created_ts, "kind": t.kind, "bound": bool(t.bound_key)}
        if t.bound_key:
            v["key_thumbprint"] = thumbprint(t.bound_key)
        return v

    @bp.post("/api/v1/tokens")
    def create_token():
        b = _body()
        label = b.get("label")
        if label is not None and (not isinstance(label, str) or len(label) > 100):
            return jsonify(error="bad_label", detail="label must be a string up to 100 chars"), 422
        if b.get("kind", "api") != "api":       # extension tokens come only from the extension sign-in (OAuth, phone)
            return jsonify(error="bad_kind", detail="only kind api can be created here"), 422
        scopes, device_id = b.get("scopes"), b.get("device_id")
        if (not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)
                or (device_id is not None and not isinstance(device_id, str))):
            return jsonify(error="bad_request", detail="scopes: list of strings required"), 422
        try:
            raw, row = services.tokens.issue_token_ex(g.account.id, set(scopes), device_id,
                                                      (label or "").strip())
        except ValueError as e:
            return jsonify(error="invalid", detail=str(e)), 422
        return jsonify(**_tview(row), token=raw), 201     # the only time the secret is shown

    @bp.get("/api/v1/tokens")
    def list_tokens():
        kind = request.args.get("kind")
        if kind is not None and kind not in KINDS:
            return jsonify(error="bad_kind", detail="kind must be api or extension"), 422
        return jsonify(tokens=[_tview(t) for t in repos.tokens.list_for_account(g.account.id)
                               if kind is None or t.kind == kind])

    @bp.delete("/api/v1/tokens/<token_id>")
    def revoke_token(token_id):
        t = repos.tokens.get(token_id)
        if t is None or t.account_id != g.account.id:
            abort_json(404, "not_found")
        repos.tokens.revoke(t.id)
        return jsonify(ok=True)

    # ---------------- self-hosted FCM (spec 14a) ----------------
    def _status() -> dict:
        client = fcm.get()
        stored = bool(repos.settings.get(SETTING_KEY))
        file_cfg = bool(services.settings.fcm_service_account)
        # "stored" is about the data, independent of whether a client can be built from it (wrong master key, damage)
        source = "db" if stored else ("file" if file_cfg else None)
        opts = None
        try:
            raw = repos.settings.get(CLIENT_OPTIONS_KEY)
            d = json.loads(raw) if raw else None
            if isinstance(d, dict):
                opts = {k: d[k] for k in CLIENT_OPTION_FIELDS if k in d}
        except ValueError:
            opts = None
        stored_ts = None
        if stored:
            try:
                stored_ts = int(repos.settings.get(STORED_TS_KEY) or 0) or None
            except ValueError:
                stored_ts = None
        unusable = source is not None and client is None
        return {"configured": client is not None, "source": source, "stored": stored,
                "stored_unusable": stored and unusable, "stored_error": fcm.last_error if unusable else None,
                "stored_ts": stored_ts,
                "project_id": client.project_id if client is not None else None,
                "service_account_project_id": client.project_id if client is not None else None,
                "client_options": opts,
                "last_check": dict(fcm.last_check) if (client is not None and fcm.last_check) else None}

    def _sa_error(e: ServiceAccountError, ok_key: bool = True):
        """422 for a bad key, 504 for a timeout, 502 for an unreachable Google. Messages hold no secrets."""
        status = {"network_timeout": 504, "network_error": 502, "not_configured": 422}.get(e.code, 422)
        body = {"error": e.code, "detail": str(e)}
        if ok_key:
            body = {"ok": False, **body}
        return jsonify(body), status

    @bp.get("/api/v1/admin/fcm")
    def get_fcm():
        _admin()
        return jsonify(_status())

    @bp.put("/api/v1/admin/fcm")
    def put_fcm():
        _admin()
        rate_limit(services, f"fcmput:acct:{g.account.id}", 10, 60)
        b = _body()
        sa, opts = b.get("service_account"), b.get("client_options")
        if sa is None and opts is None:
            return jsonify(error="nothing_to_update", detail="send service_account and/or client_options"), 422
        # 'view + Reset': a stored value is never replaced in place (checked first: cheap, and Google is not contacted)
        sa_stored = bool(repos.settings.get(SETTING_KEY))
        if sa is not None and not sa_stored and services.settings.fcm_service_account:
            return jsonify(error="file_sourced", detail=(
                "the service account is configured from the FCM_SERVICE_ACCOUNT file; change the file/env and "
                "restart the server (a key saved here would silently shadow the file).")), 409
        opts_raw = repos.settings.get(CLIENT_OPTIONS_KEY)       # kept: the save below is a compare-and-set on it
        taken = [n for n, v, held in (("service_account", sa, sa_stored),
                                      ("client_options", opts, client_options_complete(opts_raw)))
                 if v is not None and held]
        if taken:
            return jsonify(error="already_configured", detail=(
                " and ".join(n.replace("_", " ") for n in taken) + (" is" if len(taken) == 1 else " are") +
                " already saved. Reset it first (Reset, then add the new file): saved values are never replaced in place."
            )), 409
        info_json = None
        if sa is not None:
            if isinstance(sa, str):
                # validate_service_account treats non-JSON strings as file paths: never allow that here
                if not sa.lstrip().startswith("{"):
                    return jsonify(error="invalid_service_account", detail="service account is not valid JSON"), 422
                try:
                    sa = json.loads(sa)
                except ValueError:
                    return jsonify(error="invalid_service_account", detail="service account is not valid JSON"), 422
            if not isinstance(sa, dict):
                return jsonify(error="invalid_service_account",
                               detail="service account must be a JSON object"), 422
            info_json = json.dumps(sa, separators=(",", ":")).encode()
            if len(info_json) > _MAX_SA_BYTES:
                return jsonify(error="invalid_service_account", detail="service account too large"), 422
            try:
                validate_service_account(sa, token_source_factory, VALIDATE_TIMEOUT_S)
            except ServiceAccountError as e:
                return _sa_error(e, ok_key=False)
            except ValueError as e:
                return jsonify(error="invalid_service_account", detail=str(e)), 422
        clean = None
        if opts is not None:
            if not isinstance(opts, dict):
                return jsonify(error="invalid_client_options", detail="client_options must be an object"), 422
            missing = [k for k in CLIENT_OPTION_FIELDS
                       if not isinstance(opts.get(k), str) or not opts[k].strip()
                       or len(opts[k]) > _MAX_OPTION_LEN]
            if missing:
                return jsonify(error="invalid_client_options",
                               detail="missing or invalid: " + ", ".join(missing)), 422
            clean = {k: opts[k].strip() for k in CLIENT_OPTION_FIELDS}
        # everything validated: now store
        if info_json is not None:
            blob = services.crypto.encrypt(info_json, SETTING_KEY.encode())
            if not repos.settings.set_if_absent(SETTING_KEY, base64.b64encode(blob).decode()):   # atomic: lost a race
                return jsonify(error="already_configured", detail="a service account was saved meanwhile. Reset it first."), 409
            repos.settings.set(STORED_TS_KEY, str(int(services.now())))
            fcm.invalidate()
            fcm.record_check(True, int(services.now()))      # the key was just validated with Google
        if clean is not None:
            value = json.dumps(clean, separators=(",", ":"))
            saved = (repos.settings.set_if_absent(CLIENT_OPTIONS_KEY, value) if opts_raw is None
                     else repos.settings.compare_and_set(CLIENT_OPTIONS_KEY, opts_raw, value))
            if not saved:       # another administrator saved between our check and our write: never overwrite it
                if info_json is not None:       # a combined PUT: the key WAS stored above, so it is audited like any save
                    services.audit.record(g.account.id, "settings.fcm.update", "settings", "fcm", "fields=service_account")
                return jsonify(error="already_configured", detail=(
                    "client options were saved meanwhile. Reset them first (Reset, then add the new file)." +
                    (" The service account key WAS saved (it was validated and stored before the client options lost the race)."
                     if info_json is not None else ""))), 409
        services.audit.record(g.account.id, "settings.fcm.update", "settings", "fcm",
                              "fields=" + ",".join(n for n, v in (("service_account", info_json), ("client_options", clean)) if v is not None))
        return jsonify(_status())

    @bp.post("/api/v1/admin/fcm/reinit")
    def reinit_fcm():
        """Re-run validation against the stored (or file-configured) key: drop the cached client, mint a token."""
        _admin()
        rate_limit(services, f"fcmreinit:acct:{g.account.id}", 10, 60)
        try:
            client = fcm.check(VALIDATE_TIMEOUT_S)
        except ServiceAccountError as e:
            fcm.record_check(False, int(services.now()), str(e))
            services.audit.record(g.account.id, "settings.fcm.reinit", "settings", "fcm", "result=failed")
            return _sa_error(e)
        fcm.record_check(True, int(services.now()))
        services.audit.record(g.account.id, "settings.fcm.reinit", "settings", "fcm", "result=ok")
        return jsonify(ok=True, project_id=client.project_id, checked_ts=int(services.now()))

    def _confirmed() -> bool:
        """A Reset must say so: body {"confirm": "reset"} or query confirm=reset (anything else is refused)."""
        b = request.get_json(silent=True)
        v = b.get("confirm") if isinstance(b, dict) else None
        return (v if v is not None else request.args.get("confirm")) == "reset"

    def _need_confirmation():
        return jsonify(error="confirmation_required",
                       detail='send {"confirm": "reset"} (or ?confirm=reset) to confirm the reset'), 422

    @bp.delete("/api/v1/admin/fcm")
    def delete_fcm():
        """Reset the stored service account (client options are untouched; see DELETE .../client-options)."""
        _admin()
        if not _confirmed():
            return _need_confirmation()
        if not repos.settings.get(SETTING_KEY) and services.settings.fcm_service_account:
            return jsonify(error="file_sourced", detail=(
                "the service account is configured from the FCM_SERVICE_ACCOUNT file, so there is nothing stored to "
                "reset; change the file/env and restart the server.")), 409
        repos.settings.delete(SETTING_KEY)
        repos.settings.delete(STORED_TS_KEY)
        fcm.invalidate()
        fcm.clear_check()
        services.audit.record(g.account.id, "settings.fcm.reset", "settings", "fcm", "fields=service_account")
        return jsonify(_status())     # source "file" if FCM_SERVICE_ACCOUNT still points at a file

    @bp.delete("/api/v1/admin/fcm/client-options")
    def delete_fcm_client_options():
        """Reset the saved client options (the four public values from google-services.json)."""
        _admin()
        if not _confirmed():
            return _need_confirmation()
        repos.settings.delete(CLIENT_OPTIONS_KEY)
        services.audit.record(g.account.id, "settings.fcm.client_options.reset", "settings", "fcm",
                              "fields=client_options")
        return jsonify(_status())

    return bp
