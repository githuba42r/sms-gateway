"""Run-time authentication settings (Firebase sign-in, signup policy), editable from the admin UI.

Stored as one JSON document in ``SettingsRepo`` (key ``auth_settings``); the environment (``Settings``) supplies the
defaults, so an operator who never opens the page keeps today's behaviour. Everything is read at call time, so changes
apply without a restart. Local username/password sign-in is not a setting: it is always on (lockout protection)."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from .config import Settings
from .db.repos import SettingsRepo

KEY = "auth_settings"
LEGACY_WEB_CONFIG_KEY = "firebase_web_config"      # pre-Task-23 settings key (JSON web config), read as a fallback
WEB_CONFIG_FIELDS = ("apiKey", "authDomain", "appId", "projectId", "messagingSenderId")
REQUIRED_WEB_FIELDS = ("apiKey", "authDomain", "appId", "projectId")
_PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{4,29}$")
_PATTERNS = {
    "apiKey": re.compile(r"^[A-Za-z0-9_-]{10,100}$"),
    "authDomain": re.compile(r"^(?=.{4,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"),
    "appId": re.compile(r"^[A-Za-z0-9:_.-]{5,200}$"),
    "projectId": _PROJECT_RE,
    "messagingSenderId": re.compile(r"^[0-9]{3,30}$"),
}
_BOOLS = ("firebase_enabled", "signup_enabled", "signup_requires_approval", "phone_signin_enabled", "google_required")


class AuthSettingsError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


class AuthConfig:
    def __init__(self, repo: SettingsRepo, env: Settings, env_project_id: Optional[str] = None):
        self._repo, self._env = repo, env
        self._env_project = env_project_id or env.firebase_project_id

    def _stored(self) -> dict:
        try:
            d = json.loads(self._repo.get(KEY) or "{}")
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    # ---- effective values ----
    def project_id(self) -> Optional[str]:
        return self._stored().get("project_id") or self._env_project or None

    def firebase_enabled(self) -> bool:
        """An explicit admin choice wins. Never chosen: the environment decides, and only
        ``IDENTITY_PROVIDER=firebase`` (with ``FIREBASE_PROJECT_ID`` or a saved project id) turns Google sign-in on."""
        return self._enabled_in(self._stored())

    def _enabled_in(self, d: dict) -> bool:
        v = d.get("firebase_enabled")
        default = self._env.identity_provider == "firebase"
        return (default if v is None else bool(v)) and bool(d.get("project_id") or self._env_project)

    def google_required(self) -> bool:
        """Google sign-in required (spec §3.4): every account that is not an administrator signs in with Google only (no
        local password sign-in or signup). Only in effect while Google sign-in is enabled and configured, so a later change
        of the Firebase configuration can never lock the users out."""
        return bool(self._stored().get("google_required")) and self.firebase_ready()

    def _legacy_web_config(self) -> Optional[dict]:
        try:
            d = json.loads(self._repo.get(LEGACY_WEB_CONFIG_KEY) or "null")
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    def signup_enabled(self) -> bool:
        v = self._stored().get("signup_enabled")
        return self._env.signup_enabled if v is None else bool(v)

    def requires_approval(self) -> bool:
        v = self._stored().get("signup_requires_approval")
        return self._env.signup_requires_approval if v is None else bool(v)

    def phone_signin_enabled(self) -> bool:
        """The administrator's choice (Settings > Authentication, step 6), else ``PHONE_SIGNIN_ENABLED``. It only takes
        effect while push (FCM) is configured (``PhoneAuthService.enabled``)."""
        v = self._stored().get("phone_signin_enabled")
        return bool(getattr(self._env, "phone_signin_enabled", False)) if v is None else bool(v)

    def web_config(self) -> Optional[dict]:
        """The public web config iff complete and consistent with the project id, else None."""
        return self._web_config_in(self._stored())

    def _web_config_in(self, d: dict) -> Optional[dict]:
        cfg = d.get("web_config")
        if not isinstance(cfg, dict):
            cfg = self._legacy_web_config()           # fallback: the pre-Task-23 settings key
        pid = d.get("project_id") or self._env_project or None
        if not isinstance(cfg, dict) or not pid or any(not cfg.get(k) for k in REQUIRED_WEB_FIELDS):
            return None
        if cfg["projectId"] != pid:
            return None
        out = {k: cfg[k] for k in WEB_CONFIG_FIELDS if cfg.get(k)}
        # the config ends up in a page and in the CSP: the legacy key was never validated, so validate it here
        if any(not isinstance(v, str) or not _PATTERNS[k].match(v) for k, v in out.items()):
            return None
        return out

    def firebase_ready(self) -> bool:
        """Enabled AND configured: the only state in which /login offers Google sign-in."""
        return self.firebase_enabled() and self.web_config() is not None

    def public_config(self) -> dict:
        cfg = self.web_config() if self.firebase_ready() else None
        return {"enabled": True, "config": cfg} if cfg else {"enabled": False}

    def describe(self) -> dict:
        return {"firebase_enabled": self.firebase_enabled(), "project_id": self.project_id(),
                "web_config": self.web_config() or (self._stored().get("web_config") or self._legacy_web_config() or None),
                "firebase_configured": self.web_config() is not None,
                "local_login_enabled": True,
                "signup_enabled": self.signup_enabled(), "signup_requires_approval": self.requires_approval(),
                "phone_signin_enabled": self.phone_signin_enabled(),
                "google_required": self.google_required()}

    # ---- update ----
    def update(self, body: Any) -> list[str]:
        """Validates then stores; returns the NAMES of the changed fields (for the audit log). Raises AuthSettingsError."""
        if not isinstance(body, dict):
            raise AuthSettingsError("bad_request", "JSON object body required")
        if body.get("local_login_enabled") is False:
            raise AuthSettingsError("local_login_cannot_be_disabled",
                                    "username/password sign-in always stays on so the server cannot lock itself out")
        known = set(_BOOLS) | {"project_id", "web_config", "local_login_enabled"}
        fields = [k for k in body if k in known and k != "local_login_enabled"]
        if not fields:
            raise AuthSettingsError("nothing_to_update", "send at least one of: " + ", ".join(sorted(known - {"local_login_enabled"})))
        cur = self._stored()
        new = dict(cur)
        for k in _BOOLS:
            if k in body:
                if not isinstance(body[k], bool):
                    raise AuthSettingsError("invalid", f"{k} must be true or false")
                new[k] = body[k]
        if "project_id" in body:
            pid = body["project_id"]
            if pid in (None, ""):
                new.pop("project_id", None)
            elif not isinstance(pid, str) or not _PROJECT_RE.match(pid):
                raise AuthSettingsError("invalid_project_id", "project_id must look like a Firebase project id")
            else:
                new["project_id"] = pid
        if "web_config" in body:
            wc = body["web_config"]
            if wc is None:
                new.pop("web_config", None)
            else:
                if not isinstance(wc, dict):
                    raise AuthSettingsError("invalid_web_config", "web_config must be an object")
                clean = {}
                for k in WEB_CONFIG_FIELDS:
                    v = wc.get(k)
                    if v in (None, ""):
                        continue
                    if not isinstance(v, str) or not _PATTERNS[k].match(v):
                        raise AuthSettingsError("invalid_web_config", f"web_config.{k} is not valid")
                    clean[k] = v
                missing = [k for k in REQUIRED_WEB_FIELDS if k not in clean]
                if missing:
                    raise AuthSettingsError("invalid_web_config", "web_config missing: " + ", ".join(missing))
                new["web_config"] = clean
        pid = new.get("project_id") or self._env_project
        wc = new.get("web_config")
        if wc and pid and wc.get("projectId") != pid:
            raise AuthSettingsError("project_mismatch", "web_config.projectId must equal project_id")
        if new.get("firebase_enabled") and (not pid or not wc):
            raise AuthSettingsError("firebase_not_configured",
                                    "set project_id and the complete web_config before enabling Firebase sign-in")
        if new.get("google_required"):
            ready = self._enabled_in(new) and self._web_config_in(new) is not None
            if body.get("google_required") is True and not ready:
                raise AuthSettingsError("google_not_ready",
                                        "Google sign-in must be enabled and configured before it can be required")
            if not ready:
                raise AuthSettingsError("google_required_on",
                                        "turn off \"Require Google sign-in\" before switching Google sign-in off or changing its setup")
        self._repo.set(KEY, json.dumps(new, separators=(",", ":"), sort_keys=True))
        return fields
