"""Minimal FCM HTTP v1 client. Never logs tokens, push keys or private keys."""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
SETTING_KEY = "fcm_service_account"
CLIENT_OPTIONS_KEY = "fcm_client_options"
CLIENT_OPTION_FIELDS = ("projectId", "applicationId", "apiKey", "gcmSenderId")
_REQUIRED = ("type", "project_id", "private_key", "client_email")
# Task 71 (L4): the service-account JSON is admin-supplied and google-auth POSTs a signed JWT to its ``token_uri``. Pinned
# to Google's OAuth token endpoints (the current one and the two older ones Google still issues in key files), so a key
# file cannot make the server send requests to an internal address. ``project_id`` goes into the FCM URL path: only
# Google project-id characters (plus the legacy ``domain.com:project`` form) are accepted.
GOOGLE_TOKEN_URIS = ("https://oauth2.googleapis.com/token",
                     "https://accounts.google.com/o/oauth2/token",
                     "https://www.googleapis.com/oauth2/v4/token")
_PROJECT_ID = re.compile(r"^(?:[a-z0-9][a-z0-9.-]{0,62}:)?[a-z0-9][a-z0-9-]{0,62}$")


def check_endpoints(info: dict) -> dict:
    """Returns ``info`` with ``token_uri`` set (Google's default when absent). Raises ValueError (ServiceAccountError
    from validate_service_account) for a foreign token_uri or a project_id that could alter the FCM URL path."""
    uri = info.get("token_uri")
    if uri is not None and uri not in GOOGLE_TOKEN_URIS:
        raise ValueError("token_uri must be Google's OAuth token endpoint (" + GOOGLE_TOKEN_URIS[0] + ")")
    pid = info.get("project_id")
    if not isinstance(pid, str) or not _PROJECT_ID.match(pid):
        raise ValueError("project_id is not a valid Google Cloud project id")
    return info if uri is not None else {**info, "token_uri": GOOGLE_TOKEN_URIS[0]}


def client_options_complete(raw) -> bool:
    """True iff the stored client-options JSON holds all four values (the 'Step 1 is done' state)."""
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return False
    return isinstance(d, dict) and all(isinstance(d.get(k), str) and d[k].strip() for k in CLIENT_OPTION_FIELDS)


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


TOKEN_HTTP_TIMEOUT_S = 10      # google-auth's own default is 120 s: a timed-out validation would hold a thread that long


def bounded_request(session=None):
    """A google-auth transport Request whose HTTP calls never wait longer than TOKEN_HTTP_TIMEOUT_S."""
    from google.auth.transport.requests import Request

    class _BoundedRequest(Request):
        def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
            return super().__call__(url, method=method, body=body, headers=headers,
                                    timeout=TOKEN_HTTP_TIMEOUT_S, **kwargs)
    return _BoundedRequest(session)


def google_token_source(info: dict) -> TokenSource:
    from google.oauth2 import service_account
    creds = service_account.Credentials.from_service_account_info(check_endpoints(info), scopes=[SCOPE])

    def source() -> str:
        if not creds.valid:
            creds.refresh(bounded_request())
        return creds.token

    def invalidate() -> None:
        creds.token = None
    source.invalidate = invalidate  # type: ignore[attr-defined]
    return source


class FcmClient:
    def __init__(self, service_account_info: dict, transport: Transport = default_transport,
                 token_source: Optional[TokenSource] = None):
        self.project_id = check_endpoints(service_account_info)["project_id"]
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


class ServiceAccountError(ValueError):
    """A readable, secret-free failure. ``code`` is the API error code (invalid_service_account | network_timeout)."""

    def __init__(self, message: str, code: str = "invalid_service_account"):
        super().__init__(message)
        self.code = code


WRONG_FILE_GOOGLE_SERVICES = (
    'This is google-services.json (public client config), not a service-account key. Put it in the Client '
    'options box (use "Load from google-services.json"). The service-account key comes from Project '
    'settings \u2192 Service accounts \u2192 Generate new private key.')
WRONG_FILE_OAUTH_CLIENT = (
    'This is an OAuth client secret file (Google Cloud \u2192 Credentials), not a service-account key. '
    'The service-account key comes from Firebase console \u2192 Project settings \u2192 Service accounts \u2192 '
    'Generate new private key.')
MISSING_FIELDS_HELP = (
    ' A service-account key is a JSON file with "type": "service_account", a project_id, a private_key '
    'and a client_email. Download it from Firebase console \u2192 Project settings \u2192 Service accounts '
    '\u2192 Generate new private key.')


def classify_wrong_file(info: dict) -> Optional[ServiceAccountError]:
    """Recognise the other Firebase/Google JSON files by shape (never echoes any content)."""
    if "project_info" in info and "client" in info:
        return ServiceAccountError(WRONG_FILE_GOOGLE_SERVICES, "wrong_file_google_services")
    if ("installed" in info or "web" in info) and not info.get("private_key"):
        return ServiceAccountError(WRONG_FILE_OAUTH_CLIENT, "wrong_file_oauth_client")
    return None


def describe_mint_error(e: BaseException) -> ServiceAccountError:
    """Map an exception from minting an OAuth token to a readable message. Never includes exception text
    (it can echo key material); only the exception type is used to choose the wording."""
    name = type(e).__name__
    if isinstance(e, TimeoutError) or "Timeout" in name or "timed out" in str(e).lower():
        return ServiceAccountError("timed out talking to Google: check the server's network access to "
                                   "oauth2.googleapis.com", "network_timeout")
    if "Transport" in name or "Connection" in name or "Resolution" in name:
        return ServiceAccountError(f"could not reach Google to validate the key ({name}): check the server's "
                                   "network and DNS access to oauth2.googleapis.com", "network_error")
    if name == "RefreshError":
        return ServiceAccountError("Google rejected the key (revoked, deleted, wrong project, or the server "
                                   "clock is wrong): generate a new private key and try again")
    if name in ("MalformedError", "ValueError", "KeyError", "TypeError"):
        return ServiceAccountError(f"the private key could not be read ({name}): paste the complete, unmodified "
                                   "JSON file downloaded from Firebase")
    return ServiceAccountError(f"could not mint an OAuth token from the service account ({name})")


def mint_bounded(source: Callable[[], str], timeout_s: float) -> str:
    """Call ``source()`` on a daemon thread and give up after ``timeout_s`` (google-auth's own HTTP timeout is
    120 s, far too long for a request). Raises ServiceAccountError."""
    box: dict = {}

    def run() -> None:
        try:
            box["token"] = source()
        except BaseException as e:  # noqa: BLE001
            box["err"] = e
    t = threading.Thread(target=run, name="fcm-mint", daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        raise describe_mint_error(TimeoutError())
    if "err" in box:
        raise describe_mint_error(box["err"])
    if not box.get("token"):
        raise ServiceAccountError("could not mint an OAuth token from the service account")
    return box["token"]


def validate_service_account(src, token_source_factory: Callable[[dict], TokenSource]
                             = google_token_source, timeout_s: float = 15.0) -> None:
    """Raises ServiceAccountError (a ValueError) with a readable message if the service account is unusable."""
    try:
        info = _load_info(src)
    except ValueError as e:
        raise ServiceAccountError(str(e)) from e
    wrong = classify_wrong_file(info)
    if wrong:
        raise wrong
    missing = [k for k in _REQUIRED if not info.get(k)]
    if missing:
        raise ServiceAccountError("service account missing fields: " + ", ".join(missing) + "." + MISSING_FIELDS_HELP)
    if info["type"] != "service_account":
        raise ServiceAccountError("service account type must be 'service_account'")
    try:
        info = check_endpoints(info)
    except ValueError as e:
        raise ServiceAccountError(str(e)) from e
    try:
        source = token_source_factory(info)
    except Exception as e:  # noqa: BLE001
        raise describe_mint_error(e) from e
    mint_bounded(source, timeout_s)


def _describe_load_error(stage: str, e: BaseException, source: str = "db") -> str:
    """Accurate, secret-free wording for a stored/configured key that cannot be turned into a client. The advice
    depends on where the key lives: a stored key must be Reset before a new one can be added; a file is fixed on disk."""
    fix = ("press Reset service-account key on this page first, then add the key again" if source == "db"
           else "fix the file named by FCM_SERVICE_ACCOUNT (or unset it) and restart the server")
    if stage == "decrypt":
        return ("the stored service account could not be decrypted or parsed (was the master key changed or the "
                "data damaged?): " + fix)
    if stage == "fields":
        return ("the service account is missing required fields (" + ", ".join(_REQUIRED) + "): " + fix)
    if stage == "endpoints":
        return "the service account is not usable: " + str(e) + ": " + fix
    if stage == "load":
        return str(e) if isinstance(e, ValueError) else "the service account file could not be read"
    return describe_mint_error(e).args[0]


class FcmProvider:
    """Resolves the FcmClient: encrypted DB setting first, else configured file, else None."""

    def __init__(self, settings_repo, crypto, settings, transport: Transport = default_transport,
                 token_source_factory: Callable[[dict], TokenSource] = google_token_source):
        self._repo, self._crypto, self._settings = settings_repo, crypto, settings
        self._transport, self._factory = transport, token_source_factory
        self._client: Optional[FcmClient] = None
        self._sig: object = object()  # sentinel: never equal to a real signature
        self.last_error: Optional[str] = None
        self.last_check: Optional[dict] = None   # {ok, ts[, error]} of the latest validation; None = unknown

    def invalidate(self) -> None:
        self._sig = object()
        self._client = None

    def set_token_source_factory(self, factory: Callable[[dict], TokenSource]) -> None:
        """Public seam (tests, embedding): replace how tokens are minted and drop the cached client."""
        self._factory = factory
        self.invalidate()

    def record_check(self, ok: bool, ts: int, error: Optional[str] = None) -> None:
        """Remember the result of the last validation; a failure also drops the cached client."""
        self.last_check = {"ok": True, "ts": ts} if ok else {"ok": False, "ts": ts, "error": error or "check failed"}
        if not ok:
            self.invalidate()

    def clear_check(self) -> None:
        """Forget the last validation result (unknown again); the cached client is left alone."""
        self.last_check = None

    def has_source(self) -> bool:
        """True iff a key is stored or a key file is configured, whether or not it can be turned into a client."""
        return bool(self._repo.get(SETTING_KEY) or self._settings.fcm_service_account)

    def check(self, timeout_s: float = 15.0) -> FcmClient:
        """Drop the cache, rebuild the client from the stored key and mint a fresh token (bounded).
        Raises ServiceAccountError; code ``not_configured`` when nothing is configured."""
        self.invalidate()
        client = self.get()
        if client is None:
            if self._sig is None:
                raise ServiceAccountError("no service account is configured", "not_configured")
            raise ServiceAccountError(self.last_error or "the stored service account is unusable")
        inv = getattr(client._token, "invalidate", None)
        if inv:
            inv()
        mint_bounded(client._token, timeout_s)
        return client

    def get(self) -> Optional[FcmClient]:
        raw = self._repo.get(SETTING_KEY)
        path = self._settings.fcm_service_account
        sig = ("db", raw) if raw else (("file", str(path)) if path else None)
        if sig == self._sig:
            return self._client
        self._sig, self._client, self.last_error = sig, None, None
        if sig is None:
            log.warning("fcm: no service account configured; doorbells disabled")
            return None
        stage = "load"
        try:
            if raw:
                stage = "decrypt"
                blob = base64.b64decode(raw, validate=True)
                info = json.loads(self._crypto.decrypt(blob, SETTING_KEY.encode()))
            else:
                info = _load_info(path)
            stage = "fields"
            missing = [k for k in _REQUIRED if not info.get(k)]
            if missing:
                raise ValueError("missing fields: " + ", ".join(missing))
            stage = "endpoints"
            info = check_endpoints(info)
            stage = "key"
            self._client = FcmClient(info, self._transport, self._factory(info))
        except Exception as e:  # noqa: BLE001
            self.last_error = _describe_load_error(stage, e, sig[0])
            log.error("fcm: service account unusable (%s source, %s): %s", sig[0], stage, type(e).__name__)
            self._client = None
        return self._client
