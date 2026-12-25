from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Mapping

_PROVIDERS = ("local", "firebase")
_TRUE = {"1", "true", "yes"}


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in _TRUE


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as e:
        raise ValueError(f"{name} must be an integer") from e


def _required(env: Mapping[str, str], name: str) -> str:
    val = env.get(name)
    if not val:
        raise ValueError(f"{name} is required")
    return val


@dataclass(frozen=True)
class Settings:
    public_url: str
    master_key_file: Path
    server_key_file: Path
    database_url: str = "sqlite:///data/smsgw.db"
    identity_provider: Literal["local", "firebase"] = "local"
    fcm_service_account: Path | None = None
    default_region: str = "AU"
    signup_enabled: bool = False
    signup_requires_approval: bool = True
    phone_signin_enabled: bool = False
    firebase_project_id: str | None = None
    allow_private_webhooks: bool = False
    heartbeat_default_s: int = 3600
    lease_s: int = 120
    job_ttl_s: int = 86400
    trust_proxy: bool = False
    send_rate_per_min: int = 60
    host: str = "0.0.0.0"
    port: int = 8080
    # outgoing email (env; the /admin/email page overrides these). Empty host = email not configured.
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: str | None = field(default=None, repr=False)
    smtp_from: str | None = None
    smtp_security: str = "starttls"
    smtp_allow_insecure_auth: bool = False   # permit AUTH without TLS to a non-local host
    # live updates (Task 48): every open /api/v1/events stream holds one waitress worker thread
    waitress_threads: int = 32
    sse_max_streams: int = 16
    sse_max_streams_per_account: int = 6
    # Task 71 (L9): per client address (IPv6: /64), and slots kept for accounts with no stream yet (<= a quarter of the cap)
    sse_max_streams_per_ip: int = 8
    sse_reserved_streams: int = 4
    # Task 50: a named `ping` event (also the keepalive) every this many seconds while a stream is idle; the web app
    # treats a stream that stayed silent for 30 s as down. A stream is ended after sse_max_stream_s (0 = never); the
    # browser reconnects and resumes, which frees the thread of a client a proxy forgot to disconnect.
    sse_keepalive_s: int = 10
    sse_max_stream_s: int = 1800
    # MMS (docs/superpowers/specs/2026-12-25-mms-design.md §3.2)
    mms_enabled: bool = True
    mms_max_attachment_bytes: int = 2 * 1024 * 1024
    mms_max_attachments: int = 10
    mms_send_fallback_limit: int = 300 * 1024
    mms_max_part_bytes: int = 8 * 1024 * 1024
    mms_max_message_bytes: int = 16 * 1024 * 1024
    mms_quota_bytes: int = 1024 ** 3
    mms_staged_ttl_s: int = 86400
    lease_mms_s: int = 600
    mms_send_rate_per_hour: int = 30
    # §8.1 (extension-oauth spec): ring a phone's `contacts` doorbell when its last completed sync is older than this
    # (seconds); 0 = never. At most once per interval per device, jittered (contactrefresh.py).
    contacts_refresh_s: int = 21600

    def __post_init__(self):
        if self.sse_max_streams < 0 or self.sse_max_streams_per_account < 1:
            raise ValueError("SSE_MAX_STREAMS must be >= 0 and SSE_MAX_STREAMS_PER_ACCOUNT >= 1")
        if self.sse_max_streams_per_ip < 1 or self.sse_reserved_streams < 0:
            raise ValueError("SSE_MAX_STREAMS_PER_IP must be >= 1 and SSE_RESERVED_STREAMS >= 0")
        if not 1 <= self.sse_keepalive_s <= 25:
            raise ValueError("SSE_KEEPALIVE_S must be between 1 and 25 (the web app expects a ping within 30 s)")
        if self.sse_max_stream_s < 0:
            raise ValueError("SSE_MAX_STREAM_S must be >= 0 (0 = no limit)")
        for name in ("mms_max_attachment_bytes", "mms_max_attachments", "mms_send_fallback_limit", "mms_max_part_bytes",
                     "mms_max_message_bytes", "mms_quota_bytes", "mms_staged_ttl_s", "lease_mms_s",
                     "mms_send_rate_per_hour"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name.upper()} must be >= 1")
        if self.contacts_refresh_s != 0 and self.contacts_refresh_s < CONTACTS_REFRESH_MIN_S:
            raise ValueError(f"CONTACTS_REFRESH_S must be 0 (off) or at least {CONTACTS_REFRESH_MIN_S}")
        if self.waitress_threads < self.sse_max_streams + SSE_SPARE_THREADS:
            raise ValueError(f"WAITRESS_THREADS ({self.waitress_threads}) must be at least SSE_MAX_STREAMS "
                             f"({self.sse_max_streams}) + {SSE_SPARE_THREADS}: live-update streams each hold a "
                             "worker thread and normal requests need free ones")


_SMTP_SECURITIES = ("starttls", "ssl", "none")
SSE_SPARE_THREADS = 8
CONTACTS_REFRESH_MIN_S = 600


def load_settings(env: Mapping[str, str]) -> Settings:
    smtp_security = (env.get("SMTP_SECURITY") or "starttls").strip().lower()
    if smtp_security not in _SMTP_SECURITIES:
        raise ValueError(f"SMTP_SECURITY must be one of {_SMTP_SECURITIES}, got {smtp_security!r}")
    provider = env.get("IDENTITY_PROVIDER") or "local"
    if provider not in _PROVIDERS:
        raise ValueError(f"IDENTITY_PROVIDER must be one of {_PROVIDERS}, got {provider!r}")
    if smtp_security == "none" and env.get("SMTP_HOST") and (env.get("SMTP_USER") or env.get("SMTP_PASSWORD")):
        logging.getLogger(__name__).warning(
            "SMTP_SECURITY=none with SMTP credentials set: they would cross the network unencrypted "
            "(the mailer refuses this for non-local hosts unless SMTP_ALLOW_INSECURE_AUTH=true)")
    fcm = env.get("FCM_SERVICE_ACCOUNT")
    return Settings(
        public_url=_required(env, "PUBLIC_URL"),
        master_key_file=Path(_required(env, "MASTER_KEY_FILE")),
        server_key_file=Path(_required(env, "SERVER_KEY_FILE")),
        database_url=env.get("DATABASE_URL") or "sqlite:///data/smsgw.db",
        identity_provider=provider,  # type: ignore[arg-type]
        fcm_service_account=Path(fcm) if fcm else None,
        default_region=env.get("DEFAULT_REGION") or "AU",
        signup_enabled=_bool(env, "SIGNUP_ENABLED", False),
        signup_requires_approval=_bool(env, "SIGNUP_REQUIRES_APPROVAL", True),
        phone_signin_enabled=_bool(env, "PHONE_SIGNIN_ENABLED", False),
        firebase_project_id=env.get("FIREBASE_PROJECT_ID") or None,
        allow_private_webhooks=_bool(env, "ALLOW_PRIVATE_WEBHOOKS", False),
        heartbeat_default_s=_int(env, "HEARTBEAT_DEFAULT_S", 3600),
        lease_s=_int(env, "LEASE_S", 120),
        job_ttl_s=_int(env, "JOB_TTL_S", 86400),
        trust_proxy=_bool(env, "TRUST_PROXY", False),
        send_rate_per_min=_int(env, "SEND_RATE_PER_MIN", 60),
        host=env.get("HOST") or "0.0.0.0",
        port=_int(env, "PORT", 8080),
        smtp_host=env.get("SMTP_HOST") or None,
        smtp_port=_int(env, "SMTP_PORT", 0) or None,
        smtp_user=env.get("SMTP_USER") or None,
        smtp_password=env.get("SMTP_PASSWORD") or None,
        smtp_from=env.get("SMTP_FROM") or None,
        smtp_security=smtp_security,
        smtp_allow_insecure_auth=_bool(env, "SMTP_ALLOW_INSECURE_AUTH", False),
        waitress_threads=_int(env, "WAITRESS_THREADS", 32),
        sse_max_streams=_int(env, "SSE_MAX_STREAMS", 16),
        sse_max_streams_per_account=_int(env, "SSE_MAX_STREAMS_PER_ACCOUNT", 6),
        sse_max_streams_per_ip=_int(env, "SSE_MAX_STREAMS_PER_IP", 8),
        sse_reserved_streams=_int(env, "SSE_RESERVED_STREAMS", 4),
        sse_keepalive_s=_int(env, "SSE_KEEPALIVE_S", 10),
        sse_max_stream_s=_int(env, "SSE_MAX_STREAM_S", 1800),
        mms_enabled=_bool(env, "MMS_ENABLED", True),
        mms_max_attachment_bytes=_int(env, "MMS_MAX_ATTACHMENT_BYTES", 2 * 1024 * 1024),
        mms_max_attachments=_int(env, "MMS_MAX_ATTACHMENTS", 10),
        mms_send_fallback_limit=_int(env, "MMS_SEND_FALLBACK_LIMIT", 300 * 1024),
        mms_max_part_bytes=_int(env, "MMS_MAX_PART_BYTES", 8 * 1024 * 1024),
        mms_max_message_bytes=_int(env, "MMS_MAX_MESSAGE_BYTES", 16 * 1024 * 1024),
        mms_quota_bytes=_int(env, "MMS_QUOTA_BYTES", 1024 ** 3),
        mms_staged_ttl_s=_int(env, "MMS_STAGED_TTL_S", 86400),
        lease_mms_s=_int(env, "LEASE_MMS_S", 600),
        mms_send_rate_per_hour=_int(env, "MMS_SEND_RATE_PER_HOUR", 30),
        contacts_refresh_s=_int(env, "CONTACTS_REFRESH_S", 21600),
    )
