"""Entities (frozen dataclasses) and repository Protocols (named operations only)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, Sequence


class Conflict(Exception):
    """Unique-constraint violation (duplicate username, idempotency key, ...)."""


class AttachmentGone(Exception):
    """A staged MMS upload was taken (sent, deleted or expired) by another request while this one was using it."""


class _Keep:
    def __repr__(self) -> str:
        return "KEEP"


KEEP: Any = _Keep()          # "leave this field as it is" (AccountRepo.update_profile)


class EmailTaken(Conflict):
    """The (case-insensitive) email address already belongs to another account."""


@dataclass(frozen=True)
class NumberHolder:
    """Who holds a phone number (or a phone, by hardware id) that another account tried to register: the holding account and
    its non-revoked devices that report it (empty when it is the account's mobile field). ``via``: sim | mobile | hardware."""
    account_id: str
    device_ids: tuple = ()
    via: str = "sim"


class NumberConflict(Exception):
    """Number uniqueness (Task 74b): a phone number (or the phone itself) is already registered on another account. Nothing was
    written. NOT a Conflict subclass: callers that retry a lost (account, hardware_id) race must never retry this."""

    def __init__(self, holders):
        super().__init__("number_registered_elsewhere")
        self.holders = tuple(holders)


class PairingSpent(Exception):
    """The pairing token was used or expired by the time the registration's transaction consumed it (nothing was written)."""


@dataclass(frozen=True)
class Account:
    id: str
    username: str
    role: str = "user"
    status: str = "pending"
    password_hash: Optional[str] = None
    failed_logins: int = 0
    locked_until: Optional[int] = None
    default_device_id: Optional[str] = None
    created_ts: int = 0
    totp_secret_enc: Optional[bytes] = None
    totp_enabled: bool = False
    totp_last_step: Optional[int] = None
    recovery_hashes: Optional[str] = None   # JSON list of salted hashes
    email: Optional[str] = None
    email_norm: Optional[str] = None        # lower-cased; unique (NULL allowed, many accounts have none)
    email_verified: bool = False
    activated_ts: Optional[int] = None      # set once when the account first becomes active
    mobile_enc: Optional[bytes] = None      # phone sign-in: optional account mobile (E.164, encrypted)
    mobile_bidx: Optional[str] = None       # server-wide login lookup index of it (unique)
    phone_auth_suspended_until: Optional[int] = None
    session_epoch: int = 0                  # Task 71: cookie sessions of an older epoch are refused
    display_name: Optional[str] = None      # 0025: optional plain-text name (AccountService.check_display_name)
    google_link_count: int = 0              # linked Google accounts (google_links rows; read with the account, never stored)

    @property
    def google_linked(self) -> bool:
        return self.google_link_count > 0


@dataclass(frozen=True)
class GoogleLink:
    """A Google (Firebase) account the account signs in with. ``email_enc``: the verified Google email at link time
    (EnvelopeCrypto, aad = id + b":google-email"); ``via``: invitation | signup | profile."""
    id: str
    account_id: str
    uid: str
    via: str
    linked_ts: int
    email_enc: Optional[bytes] = None
    last_used_ts: Optional[int] = None


@dataclass(frozen=True)
class AuditEntry:
    id: str
    ts: int
    action: str
    actor_id: Optional[str] = None
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    detail: Optional[str] = None


@dataclass(frozen=True)
class Sim:
    device_id: str
    subscription_id: int
    number_enc: Optional[bytes] = None
    label: Optional[str] = None
    is_default: bool = False
    mms_max_bytes: Optional[int] = None     # MMS: carrier limit reported by the phone (None = unknown)
    login_bidx: Optional[str] = None        # phone sign-in: server-wide lookup index of the E.164 number


@dataclass(frozen=True)
class Device:
    id: str
    account_id: str
    name: str
    fcm_token: Optional[str] = None
    device_pubkey: Optional[str] = None
    device_auth_hash: Optional[str] = None
    push_key_enc: Optional[bytes] = None
    status: str = "active"
    last_heartbeat_ts: Optional[int] = None
    heartbeat_interval_s: Optional[int] = None
    battery: Optional[int] = None
    network: Optional[str] = None
    app_version: Optional[str] = None
    unrestricted_battery: Optional[bool] = None
    default_sim: Optional[int] = None
    created_ts: int = 0
    probe_sent_ts: Optional[int] = None
    offline_notified: bool = False
    hardware_id: Optional[str] = None
    caps: Optional[str] = None              # MMS: JSON list reported by the app (mms_recv, mms_send); None = none
    number_alert_ts: Optional[int] = None   # another account tried to register this device's number (web alert)


@dataclass(frozen=True)
class Job:
    id: str
    account_id: str
    device_id: str
    to_enc: bytes
    to_blind: str
    text_enc: bytes
    state: str = "queued"
    sim_subscription_id: Optional[int] = None
    idempotency_key: Optional[str] = None
    lease_expires_ts: Optional[int] = None
    created_ts: int = 0
    updated_ts: int = 0
    doorbell_attempts: int = 0
    next_doorbell_ts: Optional[int] = None
    failure_reason: Optional[str] = None
    segments_total: int = 0
    segments_sent: int = 0
    segments_delivered: int = 0
    segments_failed: int = 0
    matched_device_msg_id: Optional[str] = None
    kind: str = "sms"                        # sms | mms
    subject_enc: Optional[bytes] = None
    mms_message_id_blind: Optional[str] = None


@dataclass(frozen=True)
class Message:
    id: str
    account_id: str
    device_id: str
    device_msg_id: str
    direction: str
    address_enc: bytes
    address_blind: str
    body_enc: bytes
    ts_ms: int
    sim_subscription_id: Optional[int] = None
    kind: str = "sms"                        # sms | mms
    subject_enc: Optional[bytes] = None
    participants_enc: Optional[bytes] = None
    mms_message_id_blind: Optional[str] = None
    parts_pending: int = 0


@dataclass(frozen=True)
class Attachment:
    """One use of an MMS attachment (staged web upload, a job's copy, or one part of a received MMS). No bytes here."""
    id: str
    account_id: str
    content_type: str
    size: int
    state: str                               # staged | ready | pending | missing
    created_ts: int
    job_id: Optional[str] = None
    message_id: Optional[str] = None
    device_id: Optional[str] = None
    ordinal: int = 0
    role: str = "content"                    # content | thumb
    thumb_of: Optional[str] = None
    name_enc: Optional[bytes] = None
    digest_enc: Optional[bytes] = None
    blob_id: Optional[str] = None
    expires_ts: Optional[int] = None


@dataclass(frozen=True)
class LoginRequest:
    """A phone sign-in request (spec §8). account_id None = phantom."""
    id: str
    client: str
    poll_secret_hash: str
    number: int
    via: str
    status: str
    requester_ip: str
    created_ts: int
    expires_ts: int
    account_id: Optional[str] = None
    label: Optional[str] = None
    binding_hash: Optional[str] = None
    reason: Optional[str] = None
    uv: Optional[bool] = None
    requester_ua: Optional[str] = None
    rings: int = 0
    last_ring_ts: Optional[int] = None
    decided_ts: Optional[int] = None
    completed_ts: Optional[int] = None
    code_deadline_ts: Optional[int] = None
    decided_device_id: Optional[str] = None
    ident_bidx: Optional[str] = None          # the identifier's login index: supersession is per identifier (0018)
    code_challenge: Optional[str] = None      # client ``oauth`` only (0022): the PKCE S256 challenge of the phone grant
    key_thumbprint: Optional[str] = None      # client ``oauth`` only (0022): the extension key the code is bound to


@dataclass(frozen=True)
class LoginTarget:
    request_id: str
    device_id: str
    state_hash: str
    state_enc: bytes
    mobile_enc: Optional[bytes] = None
    used: bool = False


@dataclass(frozen=True)
class Contact:
    id: str
    account_id: str
    device_id: str
    source_id: str
    sync_id: str
    name_enc: bytes
    numbers_enc: bytes
    number_blinds: str
    updated_ts: int


@dataclass(frozen=True)
class WebContact:
    id: str
    account_id: str
    device_id: Optional[str]
    phone_key: Optional[str]
    name_enc: bytes
    numbers_enc: bytes
    notes_enc: Optional[bytes]
    number_blinds: str
    deleted: bool
    created_ts: int
    updated_ts: int


@dataclass(frozen=True)
class ContactChange:
    id: str
    account_id: str
    device_id: str
    web_contact_id: Optional[str]
    contact_key: Optional[str]
    op: str
    payload_enc: Optional[bytes]
    state: str
    reason: Optional[str]
    seq: int
    offered_ts: Optional[int]
    created_ts: int
    updated_ts: int
    applied_ts: Optional[int] = None


@dataclass(frozen=True)
class ContactSync:
    device_id: str
    sync_id: str
    started_ts: int
    updated_ts: int
    last_complete_ts: Optional[int] = None
    count: int = 0
    refresh_ring_ts: Optional[int] = None    # last `contacts` doorbell ring (periodic refresh, migration 0021)


@dataclass(frozen=True)
class Webhook:
    id: str
    account_id: str
    url: str
    secret_enc: bytes
    events: Sequence[str] = field(default_factory=tuple)
    device_id: Optional[str] = None
    sim_number_blind: Optional[str] = None
    sim_number_enc: Optional[bytes] = None
    template: Optional[str] = None
    enabled: bool = True


@dataclass(frozen=True)
class WebhookDelivery:
    id: str
    webhook_id: str
    event: str
    payload_enc: bytes
    status: str = "pending"  # pending | delivered | failed
    attempt: int = 0
    next_attempt_ts: Optional[int] = None
    response_status: Optional[int] = None
    response_prefix: Optional[str] = None
    created_ts: int = 0


@dataclass(frozen=True)
class ApiToken:
    id: str
    account_id: str
    token_hash: str
    scopes: Sequence[str] = field(default_factory=tuple)
    device_id: Optional[str] = None
    label: Optional[str] = None
    revoked: bool = False
    created_ts: int = 0
    bound_key: Optional[str] = None           # extension OAuth (0020): requests must be signed by this key
    kind: str = "api"                         # api | extension


@dataclass(frozen=True)
class OAuthCode:
    """A one-time OAuth authorization code (extension OAuth, 0020). Only the SHA-256 of the code is stored."""
    id: str
    code_hash: str
    account_id: str
    code_challenge: str
    key_thumbprint: str
    redirect_uri: str
    scopes: str
    expires_ts: int
    created_ts: int
    label: Optional[str] = None
    used_ts: Optional[int] = None
    token_id: Optional[str] = None


@dataclass(frozen=True)
class PairingToken:
    id: str
    account_id: str
    token_hash: str
    code: str
    expires_ts: int
    used: bool = False
    device_id: Optional[str] = None     # set in the registration's own transaction (Task 39)
    repaired: bool = False


@dataclass(frozen=True)
class AccountToken:
    id: str
    account_id: str
    kind: str                       # verify_email | invite | totp_recover | email_change | password_reset | own_* (ownchanges.py)
    token_hash: str
    expires_ts: int
    used_ts: Optional[int] = None
    meta: Optional[str] = None      # JSON text
    created_ts: int = 0


@dataclass(frozen=True)
class OutboxRow:
    id: str
    payload_enc: bytes
    attempts: int = 0
    next_attempt_ts: int = 0
    status: str = "pending"         # pending | failed
    created_ts: int = 0


class AccountRepo(Protocol):
    def create(self, username: str, *, role: str = "user", status: str = "pending",
               password_hash: Optional[str] = None,
               now: Optional[int] = None, email: Optional[str] = None,
               email_verified: bool = False,
               google_link: Optional[GoogleLink] = None) -> Account: ...  # raises Conflict (username, Google uid, email)
    def by_email(self, email: str) -> Optional[Account]: ...  # case-insensitive
    def set_email(self, account_id: str, email: str, *, verified: bool) -> None: ...  # raises Conflict
    # profile edit (own account dialog, administrator edits) in ONE transaction; only the fields passed (not KEEP) change.
    # Raises Conflict (username taken; nothing written). False when the account does not exist. (The email never changes
    # here: a new address is always confirmed by its emailed link, AccountLifecycle.request_email_change.)
    def update_profile(self, account_id: str, *, display_name: Any = KEEP, username: Any = KEEP) -> bool: ...
    def set_status_if(self, account_id: str, expected: str, new: str) -> bool: ...  # CAS
    def delete_if_status(self, account_id: str, status: str) -> bool: ...  # remove only while in that status
    # invited -> active in one transaction (CAS on status); sets the password and/or inserts the Google link (its
    # account_id is set to this account; Conflict and nothing written when the uid is linked already); the email
    # is marked verified only if the caller says so (an emailed invitation or Google's verified identical email)
    def activate_invited(self, account_id: str, *, password_hash: Optional[str], email_verified: bool,
                         google_link: Optional[GoogleLink] = None) -> bool: ...
    # delete the never-used account holding ``email_norm``: status unverified/rejected (``statuses`` can only
    # narrow that), activated_ts NULL, no devices/jobs/messages/webhooks/tokens, created at or before
    # ``created_before``; its tokens go in the same transaction. active/disabled/invited are never touched.
    def reclaim_email(self, email_norm: str, statuses: Sequence[str], created_before: int) -> bool: ...
    # housekeeping with the same never-used guard: delete unverified accounts created at/before
    # ``unverified_before`` (+tokens) and clear the email of never-used rejected accounts; returns (deleted, cleared)
    def purge_stale(self, unverified_before: int) -> tuple[int, int]: ...
    def get(self, account_id: str) -> Optional[Account]: ...
    def by_username(self, username: str) -> Optional[Account]: ...
    def by_google_uid(self, uid: str) -> Optional[Account]: ...      # the account a Google uid is linked to
    def list_pending(self) -> list[Account]: ...
    def list_all(self) -> list[Account]: ...
    def count(self) -> int: ...
    def delete(self, account_id: str) -> bool: ...  # hard delete; FK cascade removes everything it owns
    def set_status(self, account_id: str, status: str) -> None: ...
    def set_role(self, account_id: str, role: str) -> None: ...
    # Administrator-count-safe mutation (status change, role change or delete) in ONE transaction that first takes a
    # global lock row, so two concurrent admin mutations serialise on every database. ``action`` is set_status,
    # set_role or delete. Returns ok | not_found | state (``expected_status`` no longer holds) | last_admin
    # (it would leave no other active admin). ``audit`` is written in the same transaction on success.
    def guarded_change(self, account_id: str, *, action: str, new_status: Optional[str] = None,
                       new_role: Optional[str] = None, expected_status: Optional[str] = None,
                       audit: Optional["AuditEntry"] = None) -> str: ...
    def set_password_hash(self, account_id: str, password_hash: str) -> None: ...
    def bump_session_epoch(self, account_id: str) -> int: ...  # Task 71: revokes every cookie session; the new epoch
    def set_default_device(self, account_id: str, device_id: Optional[str]) -> None: ...
    def swap_default_device(self, account_id: str, expected: str, new: Optional[str]) -> bool: ...  # CAS on the current default
    def record_failed_login(self, account_id: str) -> int: ...  # returns new count
    def set_locked_until(self, account_id: str, ts: Optional[int]) -> None: ...
    def reset_failed_logins(self, account_id: str) -> None: ...
    # Atomic lockout window: reserve one attempt BEFORE verifying a credential. Returns False when the account
    # is locked / out of attempts. The attempt that reaches max_failures sets locked_until. So concurrent
    # guesses can never exceed max_failures verifications per window.
    def reserve_login_attempt(self, account_id: str, now: int, max_failures: int, lockout_s: int) -> bool: ...
    def release_login_attempt(self, account_id: str, max_failures: int) -> None: ...  # refund (password ok, 2nd step pending)
    def clear_login_failures(self, account_id: str) -> None: ...  # failed_logins = 0 and unlock
    # TOTP state. begin stores a pending (inactive) secret; enable activates it.
    def begin_totp(self, account_id: str, secret_enc: bytes) -> None: ...
    def enable_totp(self, account_id: str, *, expected_secret_enc: bytes, last_step: Optional[int],
                    recovery_hashes: str) -> bool: ...  # CAS: only while still inactive with that exact pending secret
    def disable_totp(self, account_id: str) -> None: ...  # clears secret, step and recovery hashes
    def advance_totp_step(self, account_id: str, step: int) -> bool: ...  # atomic; False if step <= stored
    def replace_recovery_hashes(self, account_id: str, expected: Optional[str], new: str) -> bool: ...  # CAS


    # phone sign-in: account mobile (unique blind index; Conflict when another account holds it) and the suspension
    def set_mobile(self, account_id: str, mobile_enc: Optional[bytes], mobile_bidx: Optional[str]) -> None: ...
    def ids_by_mobile_bidx(self, bidx: str) -> list[str]: ...
    def ids_by_sim_bidx(self, bidx: str) -> list[str]: ...   # accounts owning a non-revoked device with that SIM number
    def set_phone_auth_suspended(self, account_id: str, until: Optional[int]) -> None: ...


class LoginRequestRepo(Protocol):
    """Phone sign-in requests (spec §8). Every status change is a compare-and-swap on the current status."""
    # inserts the request and its targets in ONE transaction. Every pending request with the same ident_bidx (phantom or
    # real) becomes ``superseded``; for a real request (account_id set) the other pending requests of the account are
    # *retired*: their targets are marked used so no phone can list or approve them, while their status stays ``pending``
    # (to the browser they look exactly like a phantom and just expire). Returns the ids of the real requests superseded
    # or retired (their phones get ``auth_resolved``).
    def create(self, req: LoginRequest, targets: Sequence[LoginTarget]) -> list[str]: ...
    def get(self, request_id: str) -> Optional[LoginRequest]: ...
    def transition(self, request_id: str, expect: Sequence[str], new: str, **values) -> bool: ...
    def ring(self, request_id: str, now: int, cooldown_s: int, max_rings: int) -> bool: ...  # CAS rings+1 (resend)
    def target(self, request_id: str, device_id: str) -> Optional[LoginTarget]: ...
    def targets(self, request_id: str) -> list[LoginTarget]: ...
    def mark_target_used(self, request_id: str, device_id: str) -> bool: ...  # CAS used false -> true
    def pending_for_device(self, device_id: str, now: int) -> list[LoginRequest]: ...
    def count_recent(self, account_id: str, since: int) -> tuple[int, int]: ...  # (rings, refusals) since ``since``
    def count_pending(self, now: int) -> int: ...  # server-wide, unexpired pending requests (phantoms included)
    def purge_before(self, ts: int) -> int: ...


class AccountTokenRepo(Protocol):
    def issue(self, account_id: str, kind: str, token_hash: str, *, expires_ts: int, now: int,
              meta: Optional[str] = None) -> str: ...  # invalidates older live tokens of (account, kind)
    def consume(self, token_hash: str, kinds: Sequence[str], now: int) -> Optional[AccountToken]: ...  # atomic single use
    # consume the live (unused, unexpired) token of (account, kind) without knowing its secret
    def consume_live_for_account(self, account_id: str, kind: str, now: int) -> Optional[AccountToken]: ...
    def unconsume(self, token_id: str) -> None: ...  # undo a consume whose follow-up step failed (unconditional)
    # like unconsume, but ONE atomic statement that revives the (used) token only if NO live (unused, unexpired) token of
    # (account, kind) exists (a Resend that landed in between must not leave two live tokens). True if it was revived.
    def unconsume_if_latest(self, token_id: str, account_id: str, kind: str, now: int) -> bool: ...
    # read-only: the live (unused, unexpired) token with this hash / id of one of ``kinds``, else None (never consumes)
    def live_by_hash(self, token_hash: str, kinds: Sequence[str], now: int) -> Optional[AccountToken]: ...
    def live_by_id(self, token_id: str, kind: str, now: int) -> Optional[AccountToken]: ...
    # read-only: the live tokens of the account with one of ``kinds``, oldest first (pending administrator requests)
    def list_live_for_account(self, account_id: str, kinds: Sequence[str], now: int) -> list[AccountToken]: ...
    # atomic single use of ONE specific live token (by id); None if it is used, expired, replaced or of another kind
    def consume_by_id(self, token_id: str, kind: str, now: int) -> Optional[AccountToken]: ...
    def revoke(self, account_id: str, kind: str, now: int) -> None: ...
    def delete_for_account(self, account_id: str) -> None: ...


class OutboxRepo(Protocol):
    def add(self, payload_enc: bytes, now: int) -> str: ...
    def get(self, outbox_id: str) -> Optional[OutboxRow]: ...
    def due(self, now: int, limit: int = 50) -> list[OutboxRow]: ...
    def claim(self, outbox_id: str, *, expected_next_ts: int, new_next_ts: int) -> bool: ...  # CAS, attempts += 1
    def retry_at(self, outbox_id: str, ts: int) -> None: ...
    def fail(self, outbox_id: str) -> None: ...  # status failed, payload wiped
    def delete(self, outbox_id: str) -> None: ...
    def list_pending(self) -> list[OutboxRow]: ...


class DeviceRepo(Protocol):
    def create(self, device: Device, sims: Sequence[Sim] = (), *, claim_default: bool = False,
               pairing_id: Optional[str] = None, consume_at: Optional[int] = None,
               exclusive: bool = False) -> Device: ...
    # exclusive (Task 74b, create and repair): in the SAME transaction, serialised on the number lock row, raise NumberConflict
    # (nothing written) when another account holds one of the SIM numbers (login_bidx: a non-revoked device's SIM or the
    # account mobile field) or a non-revoked device with the same hardware_id. consume_at: consume the pairing token
    # ``pairing_id`` in the same transaction (PairingSpent when it is used/expired; nothing written).
    # Conflict on (account, hardware_id). claim_default: IN THE SAME TRANSACTION make it the account's default device
    # when the account has no default and no other device row (the "first device" rule). pairing_id (create and
    # repair): record the outcome on that pairing token in the same transaction.
    def by_hardware_id(self, account_id: str, hardware_id: str) -> Optional[Device]: ...
    # Re-pairing: ONE transaction updates the row in place (credentials, active, heartbeat fields reset), replaces the
    # SIMs and fails the device's queued (-> failed) / leased (-> unknown) jobs with ``device_repaired``.
    # False = the device is gone or ``blocked`` (nothing written).
    def repair(self, device_id: str, values: dict, sims: Sequence[Sim], now: int, *,
               claim_default_for: Optional[str] = None,
               pairing_id: Optional[str] = None, consume_at: Optional[int] = None,
               exclusive_for: Optional[str] = None) -> bool: ...  # claim_default_for=account id: first-device rule
    def get(self, device_id: str) -> Optional[Device]: ...
    def by_auth_hash(self, device_auth_hash: str) -> Optional[Device]: ...
    def list_for_account(self, account_id: str) -> list[Device]: ...
    def list_by_status(self, status: str) -> list[Device]: ...
    def list_all(self) -> list[Device]: ...
    def update_status(self, device_id: str, status: str) -> None: ...
    def update_fcm_token(self, device_id: str, fcm_token: Optional[str]) -> None: ...
    # Task 39: compare-and-swap status change (expect=None: from any status) + optional failure of the device's queued
    # jobs, ONE transaction. None = CAS lost; else the failed job ids.
    def transition(self, device_id: str, expect: Optional[Sequence[str]], new: str, *, now: Optional[int] = None,
                   fail_queued: Optional[str] = None, token_is: Optional[str] = None,
                   values: Optional[dict] = None) -> Optional[list[str]]: ...
    def update_fcm_token_if_usable(self, device_id: str, fcm_token: str) -> Optional[bool]: ...
    def repair_fcm_token(self, device_id: str, fcm_token: str) -> Optional[tuple[bool, Device]]: ...  # + in-tx row
    def mark_unregistered_if_token(self, device_id: str, sent_token: str) -> bool: ...
    def mark_unregistered_and_fail(self, device_id: str, sent_token: str, now: Optional[int],
                                   reason: Optional[str]) -> Optional[list[str]]: ...
    def update_heartbeat(self, device_id: str, ts: int, *, interval_s: Optional[int] = None,
                         battery: Optional[int] = None, network: Optional[str] = None,
                         app_version: Optional[str] = None,
                         unrestricted_battery: Optional[bool] = None, caps: Optional[str] = None) -> None: ...
    # account_id (Task 74b): numbers another account holds are written WITHOUT number and index (withheld), in the same
    # transaction as the check (number lock row). Returns [(subscription_id, NumberHolder...)] of the withheld SIMs.
    def replace_sims(self, device_id: str, sims: Sequence[Sim], account_id: Optional[str] = None) -> list: ...
    def set_number_alert(self, device_ids: Sequence[str], ts: int) -> None: ...
    def clear_number_alert(self, device_id: str) -> bool: ...   # True when an alert was set
    def list_sims(self, device_id: str) -> list[Sim]: ...
    def set_default_sim(self, device_id: str, subscription_id: Optional[int]) -> None: ...
    def rename(self, device_id: str, name: str) -> None: ...
    def mark_unreachable(self, device_id: str, probe_ts: int) -> bool: ...
    def record_probe(self, device_id: str, ts: int) -> None: ...
    def set_offline_notified(self, device_id: str, notified: bool) -> None: ...
    def delete(self, device_id: str) -> None: ...


class JobRepo(Protocol):
    def create(self, job: Job) -> Job: ...  # raises Conflict on (account, idempotency_key)
    def create_if_device_active(self, job: Job) -> bool: ...  # Task 39: False (nothing written) unless device active
    def create_all_if_device_active(self, jobs: Sequence[Job]) -> bool: ...  # Task 71: all or nothing, one device
    def announce(self, job_ids: Sequence[str]) -> None: ...  # jobs changed by another repo's transaction (live hook)
    def get(self, job_id: str) -> Optional[Job]: ...
    def by_idempotency_key(self, account_id: str, key: str) -> Optional[Job]: ...
    def lease_next(self, device_id: str, now: int, lease_s: int) -> Optional[Job]: ...
    def set_state(self, job_id: str, state: str, now: int, *, expect: Optional[str] = None,
                  failure_reason: Optional[str] = None) -> bool: ...
    def update_segments(self, job_id: str, now: int, *, total: Optional[int] = None,
                        sent: Optional[int] = None, delivered: Optional[int] = None,
                        failed: Optional[int] = None) -> None: ...
    def record_doorbell(self, job_id: str, attempts: int, next_ts: Optional[int]) -> None: ...
    def list_due_doorbells(self, now: int, limit: int = 100) -> list[Job]: ...
    def list_expired_leases(self, now: int) -> list[Job]: ...
    def list_stale_queued(self, now: int, ttl: int) -> list[Job]: ...
    def list_queued_for_device(self, device_id: str) -> list[Job]: ...
    def count_queued(self) -> int: ...
    def list_for_account(self, account_id: str, *, limit: int = 50,
                         before_ts: Optional[int] = None) -> list[Job]: ...
    # Task 53: jobs as conversation entries (ts_ms = created_ts * 1000)
    def list_page(self, account_id: str, *, address_blind: Optional[str] = None, device_id: Optional[str] = None,
                  after: Optional[tuple[int, str]] = None, limit: int = 50, descending: bool = False) -> list[Job]: ...
    def list_conversations(self, account_id: str, *, device_id: Optional[str] = None, limit: Optional[int] = None,
                           blinds: Optional[Sequence[str]] = None) -> list[tuple[Job, int]]: ...
    def unmatched_near(self, account_id: str, device_id: str, address_blind: str, ts_ms: int,
                       window_ms: int, kind: str = "sms") -> list[Job]: ...
    def claim_upload(self, job_id: str, device_msg_id: str) -> bool: ...
    def search_recent(self, account_id: str, since_ts: int, limit: int = 1000,
                      device_id: Optional[str] = None) -> list[Job]: ...  # Task 39: newest first
    def by_matched_upload(self, device_id: str, device_msg_id: str) -> Optional[Job]: ...


class MessageRepo(Protocol):
    def insert_if_new(self, device_id: str, device_msg_id: str, *, account_id: str,
                      direction: str, address_enc: bytes, address_blind: str,
                      body_enc: bytes, ts_ms: int,
                      sim_subscription_id: Optional[int] = None,
                      message_id: Optional[str] = None) -> bool: ...
    def get(self, message_id: str) -> Optional[Message]: ...
    def get_by_device_msg(self, device_id: str, device_msg_id: str) -> Optional[Message]: ...
    def list_conversation(self, account_id: str, address_blind: str, *, limit: int = 50,
                          before_ts_ms: Optional[int] = None, device_id: Optional[str] = None) -> list[Message]: ...
    def list_for_account(self, account_id: str, *, after_ts_ms: int = 0,
                         limit: int = 100) -> list[Message]: ...
    def search_recent(self, account_id: str, since_ts_ms: int, limit: int = 1000,
                      device_id: Optional[str] = None) -> list[Message]: ...
    def list_page(self, account_id: str, *, address_blind: Optional[str] = None,
                  device_id: Optional[str] = None, after: Optional[tuple[int, str]] = None,
                  limit: int = 50, descending: bool = False) -> list[Message]: ...
    def list_conversations(self, account_id: str, *, device_id: Optional[str] = None,
                           limit: Optional[int] = 100, blinds: Optional[Sequence[str]] = None
                           ) -> list[tuple[Message, int]]: ...
    def out_job_candidates(self, account_id: str, *, device_id: Optional[str] = None,
                           address_blind: Optional[str] = None, window_ms: int,
                           limit: int = 5000) -> list[tuple[Message, Job]]: ...
    def max_device_ts(self, device_id: str) -> Optional[int]: ...
    # Task 55: deletion with tombstones (dedupe keys only)
    def is_tombstoned(self, device_id: str, device_msg_id: str) -> bool: ...
    def claim_job_tombstone(self, device_id: str, address_blind: str, body_blind: str, ts_ms: int, window_ms: int,
                            device_msg_id: str) -> bool: ...
    def delete_message(self, account_id: str, message_id: str, now: Optional[int] = None) -> Optional[Message]: ...
    def delete_job(self, account_id: str, job_id: str, body_blind: str, hidden_message_ids: Sequence[str] = (),
                   now: Optional[int] = None) -> tuple[str, Optional[Job]]: ...
    # Task 56: bulk delete, stars, read markers
    def bulk_delete(self, account_id: str, message_ids: Sequence[str], jobs: Sequence[tuple[str, str, Sequence[str]]],
                    now: Optional[int] = None) -> dict: ...
    def conversation_rows(self, account_id: str, address_blind: str, before_ts_ms: Optional[int] = None) -> list[tuple[str, int, str]]: ...
    def conversation_jobs(self, account_id: str, address_blind: str, before_ts_ms: Optional[int] = None) -> list[Job]: ...
    def star(self, account_id: str, entry_id: str, device_id: str, now: Optional[int] = None) -> None: ...
    def unstar(self, account_id: str, entry_id: str) -> int: ...
    def starred_among(self, account_id: str, entry_ids: Sequence[str]) -> set[str]: ...
    def starred_ids(self, account_id: str) -> set[str]: ...
    def mark_read(self, account_id: str, conv_blind: str, up_to_ms: int, now: Optional[int] = None) -> bool: ...
    def max_inbound_ts(self, account_id: str, address_blind: str) -> Optional[int]: ...
    def unread_counts(self, account_id: str, floor_ms: int, *, device_id: Optional[str] = None,
                      blinds: Optional[Sequence[str]] = None) -> dict[str, int]: ...


class BlobStore(Protocol):
    """Ciphertext storage for attachment bytes (default: the ``attachment_blobs`` table)."""
    def put(self, blob_id: str, account_id: str, data: bytes, now: int) -> None: ...
    def get(self, blob_id: str) -> Optional[bytes]: ...
    def delete(self, blob_ids: Sequence[str]) -> int: ...                  # only blobs no attachment row references
    def delete_orphans(self, account_id: Optional[str] = None) -> int: ...
    def used_bytes(self, account_id: str) -> int: ...
    def total_bytes(self) -> int: ...


class AttachmentRepo(Protocol):
    def add(self, rows: Sequence[Attachment]) -> None: ...
    def get(self, attachment_id: str) -> Optional[Attachment]: ...
    def thumb_for(self, attachment_id: str) -> Optional[Attachment]: ...
    def for_entries(self, *, message_ids: Sequence[str] = (), job_ids: Sequence[str] = ()) -> list[Attachment]: ...
    def for_message(self, message_id: str) -> list[Attachment]: ...
    def for_job(self, job_id: str) -> list[Attachment]: ...
    def by_ordinal(self, message_id: str, ordinal: int) -> Optional[Attachment]: ...
    def stage(self, row: Attachment, data: bytes, quota: int, now: int) -> bool: ...  # False = over quota
    def delete_staged(self, account_id: str, attachment_id: str) -> str: ...  # deleted | not_found | in_use
    def purge_expired_staged(self, now: int) -> int: ...
    def create_job(self, job: Job, consume: Sequence[str], copies: Sequence[Attachment], now: int) -> bool: ...
    def create_jobs(self, items: Sequence[tuple], now: int) -> bool: ...  # Task 71: (job, consume, copies) all or nothing
    def job_by_mms_id(self, device_id: str, blind: str) -> Optional[Job]: ...
    def set_job_mms_id(self, job_id: str, blind: str) -> None: ...
    def mms_tombstoned(self, device_id: str, blind: str) -> bool: ...
    def insert_mms_message(self, message: Message, rows: Sequence[Attachment]) -> bool: ...  # False = duplicate
    def store_part(self, attachment_id: str, blob_id: str, account_id: str, data: bytes, content_type: str,
                   digest_enc: bytes, now: int, quota: int) -> tuple[str, Optional[int]]: ...
    def mark_missing(self, attachment_id: str) -> Optional[int]: ...


class ContactRepo(Protocol):
    def ids_for_sources(self, device_id: str, source_ids: Sequence[str]) -> dict[str, str]: ...
    def apply_page(self, device_id: str, account_id: str, sync_id: str, seq: int, rows: Sequence[Contact],
                   final: bool, now: int, max_total: int) -> tuple[str, int, int]: ...  # (status, marked, removed)
    def list_page(self, account_id: str, *, device_id: Optional[str] = None, after: Optional[str] = None,
                  limit: int = 500) -> list[Contact]: ...
    def get_for_account(self, account_id: str, contact_id: str) -> Optional[Contact]: ...
    def sync_states(self, account_id: str, device_id: Optional[str] = None) -> list[ContactSync]: ...
    def count_for_device(self, device_id: str) -> int: ...
    def delete_for_device(self, device_id: str) -> int: ...
    def delete_for_account(self, account_id: str) -> tuple[int, int]: ...  # (devices touched, contacts deleted)
    # periodic refresh (§8.1): sync states of ACTIVE, pushable devices of ACTIVE accounts that completed a sync at or before
    # ``completed_before`` and were not rung after ``rung_before`` (oldest sync first)
    def refresh_candidates(self, completed_before: int, rung_before: int, limit: int) -> list[ContactSync]: ...
    # compare-and-set claim: True when the ring time was set (it was NULL or <= ``rung_before``)
    def claim_refresh_ring(self, device_id: str, now: int, rung_before: int) -> bool: ...
    def note_ring(self, device_id: str, now: int) -> None: ...   # a ring from the web (no row = never synced: nothing)


class ContactBookRepo(Protocol):
    """Task 58: web-side contacts and the change queue for phones (rows are opaque; the service encrypts)."""
    def add_web(self, w: WebContact) -> None: ...
    def get_web(self, account_id: str, web_id: str) -> Optional[WebContact]: ...
    def update_web(self, w: WebContact) -> None: ...
    def list_web(self, account_id: str) -> list[WebContact]: ...
    def count_web(self, account_id: str) -> int: ...
    def delete_web(self, web_id: str) -> None: ...
    def add_change(self, c: ContactChange) -> ContactChange: ...
    def changes_for_account(self, account_id: str) -> list[ContactChange]: ...
    def pending_for_device(self, device_id: str, after_seq: int = 0) -> list[ContactChange]: ...
    def get_change(self, device_id: str, change_id: str) -> Optional[ContactChange]: ...
    def update_change(self, change_id: str, **values) -> None: ...
    def close_change_if_pending(self, change_id: str, **values) -> bool: ...  # Task 71: CAS on state 'pending'
    def delete_changes(self, ids: Sequence[str]) -> None: ...
    def set_web_key(self, web_id: str, phone_key: str) -> None: ...
    def expire(self, created_before: int, now: int) -> int: ...
    def has_pending(self, device_id: str) -> bool: ...
    def purge_device(self, device_id: str) -> None: ...
    def purge_account_synced(self, account_id: str) -> None: ...


class WebhookRepo(Protocol):
    def create(self, webhook: Webhook) -> Webhook: ...
    def get(self, webhook_id: str) -> Optional[Webhook]: ...
    def update(self, webhook: Webhook) -> None: ...
    def delete(self, webhook_id: str) -> None: ...
    def list_for_account(self, account_id: str) -> list[Webhook]: ...
    def list_matching(self, account_id: str, device_id: Optional[str], event: str,
                      sim_number_blind: Optional[str] = None) -> list[Webhook]: ...
    def add_delivery(self, delivery: WebhookDelivery) -> WebhookDelivery: ...
    def get_delivery(self, delivery_id: str) -> Optional[WebhookDelivery]: ...
    def update_delivery(self, delivery_id: str, *, status: str, attempt: int,
                        next_attempt_ts: Optional[int], response_status: Optional[int] = None,
                        response_prefix: Optional[str] = None) -> None: ...
    def list_due_deliveries(self, now: int, limit: int = 100) -> list[WebhookDelivery]: ...
    def list_deliveries(self, webhook_id: str, limit: int = 50) -> list[WebhookDelivery]: ...
    def prune_deliveries(self, before_ts: int, keep_per_webhook: int) -> int: ...


class TokenRepo(Protocol):
    def create(self, token: ApiToken) -> ApiToken: ...
    def by_hash(self, token_hash: str) -> Optional[ApiToken]: ...
    def get(self, token_id: str) -> Optional[ApiToken]: ...
    def list_for_account(self, account_id: str) -> list[ApiToken]: ...
    def revoke(self, token_id: str) -> None: ...


class OAuthCodeRepo(Protocol):
    def create(self, code: OAuthCode) -> OAuthCode: ...
    # one transaction: claim the unused, unexpired code; accept(code) returns the token row to insert (or None to refuse);
    # a second redemption revokes the token the code produced. -> ("issued", code, token) | ("invalid", code|None, None) |
    # ("reused", code, revoked token id or None)
    def redeem(self, code_hash: str, now: int, accept: Callable[[OAuthCode], Optional[ApiToken]]) -> tuple: ...
    def purge_before(self, ts: int) -> int: ...


class PairingRepo(Protocol):
    def create(self, token: PairingToken) -> PairingToken: ...
    def by_hash(self, token_hash: str) -> Optional[PairingToken]: ...
    def by_code(self, code: str) -> Optional[PairingToken]: ...
    def get(self, token_id: str) -> Optional[PairingToken]: ...
    def consume(self, token_id: str, now: int) -> bool: ...  # atomic; False if used/expired
    def purge_expired(self, now: int) -> int: ...


class SettingsRepo(Protocol):
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]: ...
    def set(self, key: str, value: str) -> None: ...
    def set_if_absent(self, key: str, value: str) -> bool: ...  # atomic claim; False if present
    def compare_and_set(self, key: str, expected: Optional[str], value: str) -> bool: ...  # atomic
    def delete(self, key: str) -> None: ...
    def all(self) -> dict[str, str]: ...


class NumberNoticeRepo(Protocol):
    # atomic: True (and last_ts = now) when no notice went to ``holder`` for ``attempter`` in the last ``window_s`` seconds
    def claim(self, holder_account_id: str, attempting_account_id: str, now: int, window_s: int) -> bool: ...


class AuditRepo(Protocol):
    def add(self, entry: AuditEntry) -> None: ...
    def list(self, *, limit: int = 200, action: Optional[str] = None, actor_id: Optional[str] = None,
             target_type: Optional[str] = None) -> list[AuditEntry]: ...  # newest first


class GoogleLinkRepo(Protocol):
    def get(self, link_id: str) -> Optional[GoogleLink]: ...
    def by_uid(self, uid: str) -> Optional[GoogleLink]: ...
    def list_for_account(self, account_id: str) -> list[GoogleLink]: ...      # oldest first
    def list_all(self) -> list[GoogleLink]: ...
    # one transaction under the account row's lock: ok | taken (the uid is linked to ANY account) | limit (the account holds
    # ``limit`` links) | not_found (no such account)
    def add(self, link: GoogleLink, *, limit: int) -> str: ...
    def touch(self, link_id: str, ts: int) -> None: ...                       # last_used_ts (each Google sign-in)
    # one transaction under the account row's lock: ok | not_found | last_method. The last link is never removed from an
    # account without a password, nor (``keep_last_for_users``: Google sign-in required) from a non-admin account.
    def remove(self, account_id: str, link_id: str, *, keep_last_for_users: bool) -> str: ...


@dataclass(frozen=True)
class Repos:
    accounts: AccountRepo
    devices: DeviceRepo
    jobs: JobRepo
    messages: MessageRepo
    webhooks: WebhookRepo
    tokens: TokenRepo
    pairing: PairingRepo
    settings: SettingsRepo
    account_tokens: AccountTokenRepo
    outbox: OutboxRepo
    audit: AuditRepo = None  # type: ignore[assignment]
    contacts: ContactRepo = None  # type: ignore[assignment]
    contact_book: ContactBookRepo = None  # type: ignore[assignment]
    attachments: AttachmentRepo = None  # type: ignore[assignment]
    blobs: BlobStore = None  # type: ignore[assignment]
    login_requests: LoginRequestRepo = None  # type: ignore[assignment]
    number_notices: NumberNoticeRepo = None  # type: ignore[assignment]
    oauth_codes: OAuthCodeRepo = None  # type: ignore[assignment]
    google_links: GoogleLinkRepo = None  # type: ignore[assignment]
