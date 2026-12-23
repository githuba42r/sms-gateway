"""Minimal FCM HTTP v1 client. Never logs tokens, push keys or private keys."""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
SETTING_KEY = "fcm_service_account"
_REQUIRED = ("type", "project_id", "private_key", "client_email")

Transport = Callable[[str, dict, dict], "tuple[int, dict]"]
TokenSource = Callable[[], str]


@dataclass(frozen=True)
class FcmResult:
    status: str  # ok | unregistered | invalid | retry | not_configured
    detail: Optional[str] = None


def default_transport(url: str, headers: dict, json_body: dict) -> "tuple[int, dict]":
    import requests
    r = requests.post(url, headers=headers, json=json_body, timeout=10)
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def google_token_source(info: dict) -> TokenSource:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])

    def source() -> str:
        if not creds.valid:
            creds.refresh(Request())
        return creds.token

    def invalidate() -> None:
        creds.token = None
    source.invalidate = invalidate  # type: ignore[attr-defined]
    return source


class FcmClient:
    def __init__(self, service_account_info: dict, transport: Transport = default_transport,
                 token_source: Optional[TokenSource] = None):
        self.project_id = service_account_info["project_id"]
        self._transport = transport
        self._token = token_source or google_token_source(service_account_info)
        self._url = f"https://fcm.googleapis.com/v1/projects/{self.project_id}/messages:send"

    def send(self, token: str, data: dict) -> FcmResult:
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise ValueError("FCM data keys and values must be strings")
        try:
            bearer = self._token()
        except Exception as e:  # noqa: BLE001
            log.warning("fcm: oauth token mint failed: %s", type(e).__name__)
            return FcmResult("retry", "oauth_failed")
        body = {"message": {"token": token, "data": data, "android": {"priority": "HIGH"}}}
        headers = {"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"}
        try:
            status, resp = self._transport(self._url, headers, body)
        except Exception as e:  # noqa: BLE001
            log.warning("fcm: transport error: %s", type(e).__name__)
            return FcmResult("retry", "network")
        result = _map(status, resp)
        if status == 401:
            inv = getattr(self._token, "invalidate", None)
            if inv:
                inv()
        return result


def _codes(resp: dict) -> "tuple[Optional[str], set]":
    err = (resp or {}).get("error") or {}
    if not isinstance(err, dict):
        return None, set()
    codes = set()
    for d in err.get("details") or []:
        if isinstance(d, dict) and d.get("errorCode"):
            codes.add(str(d["errorCode"]))
    return err.get("status"), codes


def _map(status: int, resp: dict) -> FcmResult:
    if 200 <= status < 300:
        return FcmResult("ok")
    code, details = _codes(resp)
    if "UNREGISTERED" in details or code == "UNREGISTERED":
        return FcmResult("unregistered", "UNREGISTERED")
    if status == 401:
        return FcmResult("retry", "auth")
    if status == 403:
        if "SENDER_ID_MISMATCH" in details:
            return FcmResult("invalid", "sender_id_mismatch")
        log.warning("fcm: 403 permission denied (server-wide, devices untouched)")
        return FcmResult("retry", "permission_denied")
    if status == 404:
        log.warning("fcm: 404 without UNREGISTERED detail (check project/API config)")
        return FcmResult("invalid", "not_found")
    if status == 429 or status >= 500:
        return FcmResult("retry", str(status))
    if code == "INVALID_ARGUMENT" or 400 <= status < 500:
        return FcmResult("invalid", code or str(status))
    return FcmResult("retry", str(status))


def _load_info(src) -> dict:
    if isinstance(src, dict):
        return src
    if isinstance(src, (str, Path)) and not str(src).lstrip().startswith("{"):
        try:
            text = Path(src).read_text()
        except OSError as e:
            raise ValueError(f"cannot read service account file: {e.strerror}") from e
    else:
        text = str(src)
    try:
        info = json.loads(text)
    except ValueError as e:
        raise ValueError("service account is not valid JSON") from e
    if not isinstance(info, dict):
        raise ValueError("service account JSON must be an object")
    return info


def validate_service_account(src, token_source_factory: Callable[[dict], TokenSource]
                             = google_token_source) -> None:
    """Raises ValueError with a readable message if the service account is unusable."""
    info = _load_info(src)
    missing = [k for k in _REQUIRED if not info.get(k)]
    if missing:
        raise ValueError("service account missing fields: " + ", ".join(missing))
    if info["type"] != "service_account":
        raise ValueError("service account type must be 'service_account'")
    try:
        token = token_source_factory(info)()
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"could not mint an OAuth token from the service account "
                         f"({type(e).__name__})") from e
    if not token:
        raise ValueError("could not mint an OAuth token from the service account")


class FcmProvider:
    """Resolves the FcmClient: encrypted DB setting first, else configured file, else None."""

    def __init__(self, settings_repo, crypto, settings, transport: Transport = default_transport,
                 token_source_factory: Callable[[dict], TokenSource] = google_token_source):
        self._repo, self._crypto, self._settings = settings_repo, crypto, settings
        self._transport, self._factory = transport, token_source_factory
        self._client: Optional[FcmClient] = None
        self._sig: object = object()  # sentinel: never equal to a real signature

    def invalidate(self) -> None:
        self._sig = object()
        self._client = None

    def get(self) -> Optional[FcmClient]:
        raw = self._repo.get(SETTING_KEY)
        path = self._settings.fcm_service_account
        sig = ("db", raw) if raw else (("file", str(path)) if path else None)
        if sig == self._sig:
            return self._client
        self._sig, self._client = sig, None
        if sig is None:
            log.warning("fcm: no service account configured; doorbells disabled")
            return None
        try:
            if raw:
                blob = base64.b64decode(raw, validate=True)
                info = json.loads(self._crypto.decrypt(blob, SETTING_KEY.encode()))
            else:
                info = _load_info(path)
            missing = [k for k in _REQUIRED if not info.get(k)]
            if missing:
                raise ValueError("missing fields")
            self._client = FcmClient(info, self._transport, self._factory(info))
        except Exception as e:  # noqa: BLE001
            log.error("fcm: service account unusable (%s source): %s", sig[0], type(e).__name__)
            self._client = None
        return self._client
