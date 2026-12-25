"""Send jobs: enqueue, lease (pull), report and expiry.

Delivery semantics are at-most-once: a leased job whose lease runs out becomes ``unknown``
and is never re-rung or requeued. A late device report may override ``unknown`` with the truth
(sent/delivered/failed); the message is never resent. ``expired`` (never leased) is final.
"""
from __future__ import annotations

import base64
import dataclasses
import json
import logging
import secrets
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from .db.repos import Account, Conflict, Device, Job, Repos
from .db.sql_common import new_id
from .phone import mask_number, normalise_number

log = logging.getLogger(__name__)

MAX_RECIPIENTS = 20
MAX_TEXT_CHARS = 1600
MAX_IDEMPOTENCY_KEY = 128
DOORBELL_MAX_ATTEMPTS = 5
DOORBELL_RETRY_S = 30 * 60

# current state -> states a device report may move it to
_TRANSITIONS = {
    "leased": {"sent", "failed"},
    "sent": {"delivered", "failed"},
    "unknown": {"sent", "delivered", "failed"},   # late truth overrides unknown
    # Task 71 (N3): `expired` is only ever reached from `queued` (never leased: the phone never had the job), so no
    # report can be true for it and it takes none
}
_REPORT_STATES = {"sent", "delivered", "failed"}


class JobError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, code: Optional[str] = None, detail: str = ""):
        super().__init__(detail or code or self.code)
        self.code = code or self.code
        self.detail = detail


class BadRequest(JobError):
    status = 422


class NoDevice(JobError):
    status, code = 409, "no_device"


class NoConnectedDevice(JobError):
    """The account has no device in status ``active`` (see docs/api.md: "connected" = active)."""
    status, code = 409, "no_connected_device"


class DeviceNotConnected(JobError):
    """The chosen device (explicit, token-bound or account default) exists but is not ``active``."""
    status, code = 409, "device_not_connected"


class PushUnavailable(JobError):
    status, code = 503, "push_unavailable"


class Forbidden(JobError):
    status, code = 403, "forbidden"


class NotFound(JobError):
    status, code = 404, "not_found"


class InvalidTransition(JobError):
    status, code = 409, "invalid_transition"


class DeviceLacksMms(JobError):
    """MMS: the chosen phone does not advertise ``mms_send`` (old app, or its "MMS sending (Beta)" toggle is off)."""
    status, code = 409, "device_lacks_mms"


class MmsDisabled(JobError):
    status, code = 403, "mms_disabled"


class IdempotencyConflict(JobError):
    """Task 71: a concurrent request with the same Idempotency-Key is still being written: retry with the same key."""
    status, code = 409, "idempotency_conflict"


@dataclass(frozen=True)
class SignedManifest:
    job_id: str
    body: bytes
    signature: str


class JobService:
    def __init__(self, repos: Repos, crypto, settings, doorbell, events, server_key,
                 now: Callable[[], float], *, mms=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._bell, self._events, self._server_key, self._now = doorbell, events, server_key, now
        self._mms = mms            # MmsService (MMS send jobs) or None

    # ---- helpers ----
    def _ts(self) -> int:
        return int(self._now())

    def decrypt_to(self, job: Job) -> str:
        return self._crypto.decrypt(job.to_enc, job.id.encode()).decode()

    def decrypt_text(self, job: Job) -> str:
        return self._crypto.decrypt(job.text_enc, job.id.encode()).decode()

    def masked_to(self, job: Job) -> str:
        return mask_number(self.decrypt_to(job))

    def _online(self, d: Device, now: int) -> bool:
        if d.last_heartbeat_ts is None:
            return False
        interval = d.heartbeat_interval_s or self._settings.heartbeat_default_s
        return now - d.last_heartbeat_ts <= 2 * interval + 60

    def _resolve_device(self, account: Account, device_id: Optional[str],
                        restrict_device_id: Optional[str]) -> Device:
        """"Connected" = status ``active``. A chosen device (explicit id, token-bound, account default) that is not
        connected is refused with ``device_not_connected``; it is never silently replaced by another device. Only
        when nothing was chosen (no default set) does an active device get picked (a recently-heard one first)."""
        if device_id is not None and restrict_device_id is not None and device_id != restrict_device_id:
            raise Forbidden("token_device_restricted")
        chosen = device_id if device_id is not None else restrict_device_id
        if chosen is not None:
            d = self._r.devices.get(chosen)
            if d is None or d.account_id != account.id:
                raise NoDevice()
            if d.status != "active":
                raise DeviceNotConnected(detail="the phone is not connected; wait for it to come online or choose another")
            return d
        devices = self._r.devices.list_for_account(account.id)
        active = [d for d in devices if d.status == "active"]
        if not active:
            raise NoConnectedDevice(detail="no phone is paired" if not devices else
                                    "no phone is connected; wait for it to come online")
        if account.default_device_id:
            d = self._r.devices.get(account.default_device_id)
            if d is not None and d.account_id == account.id:
                if d.status != "active":
                    raise DeviceNotConnected(detail="the default phone is not connected; wait for it to come online "
                                                    "or choose another device")
                return d
        now = self._ts()
        return next((d for d in active if self._online(d, now)), active[0])

    def _resolve_sim(self, device: Device, sim) -> Optional[int]:
        sims = self._r.devices.list_sims(device.id)
        if sim is not None:
            if isinstance(sim, bool):
                raise BadRequest("bad_sim", "sim must be a subscription id")
            try:
                sid = int(sim)
            except (TypeError, ValueError):
                raise BadRequest("bad_sim", "sim must be a subscription id") from None
            if sid not in {s.subscription_id for s in sims}:
                raise BadRequest("bad_sim", "unknown sim for device")
            return sid
        if device.default_sim is not None:
            return device.default_sim
        for s in sims:
            if s.is_default:
                return s.subscription_id
        return None

    # ---- enqueue ----
    def enqueue(self, account: Account, to, text, device_id: Optional[str] = None,
                sim=None, idempotency_key: Optional[str] = None, *,
                restrict_device_id: Optional[str] = None) -> list[Job]:
        return self.enqueue_ex(account, to, text, device_id, sim, idempotency_key,
                               restrict_device_id=restrict_device_id)[0]

    def enqueue_ex(self, account: Account, to, text, device_id=None, sim=None,
                   idempotency_key=None, *, restrict_device_id=None, attachments=None,
                   subject=None, _retry: bool = True) -> tuple[list[Job], bool]:
        """Returns (jobs, created). ``created`` is False when everything was an idempotent replay.
        ``attachments`` (staged upload ids) make it an MMS (one job per recipient sharing the blobs); text may then be empty."""
        if account.status != "active":
            raise Forbidden("account_inactive")
        recipients = self._validate_recipients(to)
        mms = attachments is not None and attachments != []
        if text is None and mms:
            text = ""
        if subject is not None and (not isinstance(subject, str) or len(subject) > 40):
            raise BadRequest("bad_subject", "subject must be a string of at most 40 characters")
        if subject is not None and not mms:
            raise BadRequest("bad_subject", "a subject needs attachments (it makes the message an MMS)")
        if mms and self._mms is None:
            raise MmsDisabled()
        if not isinstance(text, str) or (not mms and not text.strip()):
            raise BadRequest("empty_text")
        if len(text) > MAX_TEXT_CHARS:
            raise BadRequest("text_too_long")
        if idempotency_key is not None and not (0 < len(idempotency_key) <= MAX_IDEMPOTENCY_KEY):
            raise BadRequest("bad_idempotency_key")

        keys = [self._job_key(idempotency_key, i, len(recipients)) for i in range(len(recipients))]
        existing = [self._r.jobs.by_idempotency_key(account.id, k) if k else None for k in keys]
        if all(existing):
            return list(existing), False

        device = self._resolve_device(account, device_id, restrict_device_id)
        sim_id = self._resolve_sim(device, sim)
        plan = (self._mms.plan(account.id, device, sim_id, attachments, text, subject or None,
                               [j.id for j in existing if j is not None]) if mms else None)
        if hasattr(self._bell, "configured") and not self._bell.configured():
            raise PushUnavailable()

        # Task 71: all or nothing. Every recipient's job is built first, then written in ONE transaction (under the device
        # row lock, MMS attachments included); only then are the phones rung. A status change, a lost idempotency race or a
        # vanished staged upload writes nothing at all (before, the earlier recipients' jobs stood).
        fresh = [(i, self._build(account, device, e164, text, sim_id, key, plan, subject or None))
                 for i, (e164, key, prior) in enumerate(zip(recipients, keys, existing)) if prior is None]
        new_jobs = [j for _, j in fresh]
        try:
            ok = (self._mms.create_jobs(new_jobs, plan) if plan is not None
                  else self._r.jobs.create_all_if_device_active(new_jobs))
        except Conflict:
            # a concurrent request with the same Idempotency-Key won: answer with its jobs (a replay)
            current = [self._r.jobs.by_idempotency_key(account.id, k) if k else None for k in keys]
            if all(current):
                return list(current), False
            if _retry:
                return self.enqueue_ex(account, to, text, device_id, sim, idempotency_key,
                                       restrict_device_id=restrict_device_id, attachments=attachments,
                                       subject=subject, _retry=False)
            raise IdempotencyConflict() from None
        if not ok:
            raise DeviceNotConnected(detail="the phone is not connected; wait for it to come online or choose another")
        if plan is not None:
            self._r.jobs.announce([j.id for j in new_jobs])     # the live wrapper publishes job.updated (queued)
        for j, e164 in ((j, recipients[i]) for i, j in fresh):
            log.info("job %s queued device=%s to=%s", j.id, device.id, mask_number(e164))
        if len(new_jobs) > 1:
            log.info("enqueue: %d jobs queued in one transaction device=%s", len(new_jobs), device.id)

        out: list[Optional[Job]] = list(existing)
        for n, (i, job) in enumerate(fresh):
            try:
                out[i] = self._ring_new(device, job)
            except PushUnavailable:
                # FCM is not configured: the rest are failed too (same reason), never left queued behind the error
                for _, rest in fresh[n + 1:]:
                    self._r.jobs.set_state(rest.id, "failed", self._ts(), expect="queued",
                                           failure_reason="fcm_not_configured")
                raise
        return [j for j in out if j is not None], bool(fresh)

    @staticmethod
    def _job_key(key, i, n):
        if key is None:
            return None
        return key if n == 1 else f"{key}#{i}"

    def _validate_recipients(self, to) -> list[str]:
        items = [to] if isinstance(to, str) else to
        if not isinstance(items, (list, tuple)) or not items:
            raise BadRequest("bad_number", "at least one recipient required")
        if len(items) > MAX_RECIPIENTS:
            raise BadRequest("too_many_recipients")
        out = []
        for raw in items:
            try:
                out.append(normalise_number(raw, self._settings.default_region))
            except ValueError:
                raise BadRequest("bad_number") from None
        return out

    def _build(self, account, device, e164, text, sim_id, key, plan=None, subject=None) -> Job:
        jid, now = new_id(), self._ts()
        job = Job(id=jid, account_id=account.id, device_id=device.id,
                  to_enc=self._crypto.encrypt(e164.encode(), jid.encode()),
                  to_blind=self._crypto.blind_index(account.id, e164),
                  text_enc=self._crypto.encrypt(text.encode(), jid.encode()),
                  state="queued", sim_subscription_id=sim_id, idempotency_key=key,
                  created_ts=now, updated_ts=now)
        if plan is not None:
            job = dataclasses.replace(job, kind="mms", subject_enc=self._mms.encrypt_subject(jid, subject))
        return job

    def _ring_new(self, device: Device, job: Job) -> Job:
        res = self._bell.ring(device, "send", push_id=job.id)
        now = self._ts()
        if res.status == "ok":
            self._r.jobs.record_doorbell(job.id, 1, None)
        elif res.status == "not_configured":
            self._r.jobs.set_state(job.id, "failed", now, expect="queued",
                                   failure_reason="fcm_not_configured")
            raise PushUnavailable()
        elif res.status in ("retry", "invalid"):
            self._r.jobs.record_doorbell(job.id, 1, now + DOORBELL_RETRY_S)
        # "unregistered": DoorbellService already failed the queued jobs
        return self._r.jobs.get(job.id)

    # ---- doorbell retries (scheduler: Task 12) ----
    # Task 71 (M1 follow-up): a send doorbell's retries reuse push_id = job id, so they must seal byte-identical plaintext
    # (Task 66 made challenge_key deterministic). The one remaining input that can change between rings is server_url
    # (PUBLIC_URL, read at process start). The settings row below records since when the current PUBLIC_URL is in use;
    # a job created before that is never re-rung (its first ring sealed the old URL under the same IV). Its phone still
    # gets it from any other wake-up (heartbeat pull, another job's doorbell) within the job ttl.
    PUBLIC_URL_KEY = "doorbell_public_url"

    def note_public_url(self) -> None:
        """At start: records since when the current PUBLIC_URL is in use (0 = no change ever seen)."""
        cur = self._public_url_since()
        if cur is None or cur[0] != self._settings.public_url:
            since = 0 if cur is None else self._ts()
            self._r.settings.set(self.PUBLIC_URL_KEY, json.dumps({"url": self._settings.public_url, "since": since}))

    def _public_url_since(self) -> Optional[tuple]:
        try:
            d = json.loads(self._r.settings.get(self.PUBLIC_URL_KEY) or "null")
            return (d["url"], int(d["since"])) if isinstance(d, dict) else None
        except (ValueError, KeyError, TypeError):
            return None

    def _sealed_other_url(self, job: Job) -> bool:
        """True when the job's first doorbell may have sealed another server_url than the one a ring would seal now."""
        cur = self._public_url_since()
        if cur is None:
            return False
        url, since = cur
        return url != self._settings.public_url or job.created_ts <= since

    def due_for_doorbell(self, now: int) -> list[Job]:
        return [j for j in self._r.jobs.list_due_doorbells(now)
                if j.doorbell_attempts < DOORBELL_MAX_ATTEMPTS]

    def retry_doorbell(self, job_id: str, now: int) -> Optional[Job]:
        job = self._r.jobs.get(job_id)
        if job is None or job.state != "queued" or job.doorbell_attempts >= DOORBELL_MAX_ATTEMPTS:
            return job
        device = self._r.devices.get(job.device_id)
        if device is None:
            return job
        if self._owner_inactive(job.account_id):
            self._r.jobs.set_state(job.id, "failed", now, expect="queued", failure_reason="owner_disabled")
            return self._r.jobs.get(job.id)
        if self._sealed_other_url(job):
            log.warning("job %s: doorbell retry skipped: PUBLIC_URL changed since its first ring (same push id = same IV)",
                        job.id)
            self._r.jobs.record_doorbell(job.id, job.doorbell_attempts, None)
            return self._r.jobs.get(job.id)
        attempts = job.doorbell_attempts + 1
        res = self._bell.ring(device, "send", push_id=job.id)
        if res.status in ("retry", "invalid") and attempts < DOORBELL_MAX_ATTEMPTS:
            self._r.jobs.record_doorbell(job.id, attempts, now + DOORBELL_RETRY_S)
        else:  # delivered, or out of attempts (job then waits for ttl / a phone-initiated pull)
            self._r.jobs.record_doorbell(job.id, attempts, None)
        return self._r.jobs.get(job.id)

    # ---- pull ----
    def pull(self, device: Device, now: Optional[int] = None) -> Optional[SignedManifest]:
        now = self._ts() if now is None else now
        # a queued job past its ttl must never be leased, whether or not a sweep has run
        for j in self._r.jobs.list_stale_queued(now, self._settings.job_ttl_s):
            if j.device_id == device.id:
                self._expire_stale(j, now)
        # MMS (D12): an MMS job is leased only to a phone that advertises mms_send, with its own longer lease
        mms_ok = self._mms is not None and self._mms.can_send(device)
        job = self._r.jobs.lease_next(device.id, now, self._settings.lease_s, allow_mms=mms_ok,
                                      mms_lease_s=self._settings.lease_mms_s)
        if job is None:
            return None
        manifest = {"job_id": job.id, "to": self.decrypt_to(job), "text": self.decrypt_text(job),
                    "sim_subscription_id": job.sim_subscription_id,
                    "lease_expires": job.lease_expires_ts,
                    "challenge": base64.b64encode(secrets.token_bytes(16)).decode()}
        if job.kind == "mms":
            manifest.update(kind="mms", subject=self._mms.subject_of(job),
                            attachments=self._mms.manifest_attachments(job))
        body = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        log.info("job %s leased device=%s", job.id, device.id)
        return SignedManifest(job.id, body, self._server_key.sign(body))

    # ---- report ----
    def report(self, device: Device, job_id: str, state: str,
               segments: Optional[dict] = None, reason: Optional[str] = None,
               mms_message_id: Optional[str] = None) -> Job:
        if state not in _REPORT_STATES:
            raise BadRequest("bad_state")
        if mms_message_id is not None and (not isinstance(mms_message_id, str) or not 0 < len(mms_message_id) <= 128):
            raise BadRequest("bad_mms_message_id")
        seg = self._parse_segments(segments)
        job = self._r.jobs.get(job_id)
        if job is None or job.account_id != device.account_id:
            raise NotFound()                     # Task 71: another account's job is not this phone's business: 404
        if job.device_id != device.id:
            raise Forbidden("not_leasing_device")
        target = self._target_state(state, seg)
        now = self._ts()
        if target is None:  # partial multipart progress: record counts, keep state
            if job.state not in ("leased", "sent"):
                raise InvalidTransition(detail=f"{job.state} cannot take segment progress")
            self._note_mms_id(job, mms_message_id)
            self._r.jobs.update_segments(job.id, now, **seg)
            return self._r.jobs.get(job.id)
        if target == job.state and job.state in ("sent", "delivered", "failed"):
            self._note_mms_id(job, mms_message_id)
            if seg:
                self._r.jobs.update_segments(job.id, now, **seg)
            return self._r.jobs.get(job.id)  # idempotent repeat
        if target not in _TRANSITIONS.get(job.state, ()):
            raise InvalidTransition(detail=f"{job.state} -> {target}")
        late = job.state in ("unknown", "expired")
        note = f"late_report_after_{job.state}" if late else None
        if target == "failed":
            note = (reason or "")[:200] or note or "device_reported_failure"
        if not self._r.jobs.set_state(job.id, target, now, expect=job.state, failure_reason=note):
            raise InvalidTransition(detail="state changed concurrently")
        self._note_mms_id(job, mms_message_id)
        if seg:
            self._r.jobs.update_segments(job.id, now, **seg)
        if late:
            log.warning("job %s: late report %s overrides %s (never resent)", job.id, target, job.state)
        updated = self._r.jobs.get(job.id)
        self._emit(updated, late)
        return updated

    def _note_mms_id(self, job: Job, mms_message_id: Optional[str]) -> None:
        """Task 71 (N3): the MMS Message-ID (stored as a blind index only, for Sent-copy matching) is recorded only for a
        report that was accepted, and only once: a later report can no longer rewrite it."""
        if mms_message_id is not None and job.kind == "mms" and self._mms is not None:
            self._mms.record_mms_id(job, mms_message_id)

    @staticmethod
    def _parse_segments(seg) -> dict:
        if seg is None:
            return {}
        if not isinstance(seg, dict):
            raise BadRequest("bad_segments")
        out = {}
        for k in ("total", "sent", "delivered", "failed"):
            if k in seg:
                v = seg[k]
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise BadRequest("bad_segments")
                out[k] = v
        total = out.get("total")
        if total is not None and any(out.get(k, 0) > total for k in ("sent", "delivered", "failed")):
            raise BadRequest("bad_segments")
        return out

    @staticmethod
    def _target_state(state: str, seg: dict) -> Optional[str]:
        """Rollup: failed if any segment failed; delivered when all delivered; sent when all sent."""
        if state == "failed" or seg.get("failed", 0) > 0:
            return "failed"
        total = seg.get("total", 0)
        if total <= 0:
            return state
        if seg.get("delivered", 0) >= total:
            return "delivered"
        if seg.get("sent", 0) + seg.get("delivered", 0) >= total:
            return "sent"
        return None

    def _emit(self, job: Job, late: bool) -> None:
        payload = {"job_id": job.id, "account_id": job.account_id, "device_id": job.device_id,
                   "state": job.state, "late": late,
                   "segments": {"total": job.segments_total, "sent": job.segments_sent,
                                "delivered": job.segments_delivered, "failed": job.segments_failed}}
        try:
            self._events.on_event(f"message.{job.state}", payload)
        except Exception as e:  # noqa: BLE001
            log.error("job %s: event sink failed: %s", job.id, e.__class__.__name__)

    # ---- expiry ----
    def _owner_inactive(self, account_id: str) -> bool:
        a = self._r.accounts.get(account_id)
        return a is None or a.status != "active"

    def _expire_stale(self, j: Job, now: int) -> None:
        """A queued job past its ttl: expired, or for an MMS job whose phone never advertised mms_send, failed
        ``device_lacks_mms`` (it could never have been leased)."""
        if j.kind == "mms":
            d = self._r.devices.get(j.device_id)
            if d is None or self._mms is None or not self._mms.can_send(d):
                self._r.jobs.set_state(j.id, "failed", now, expect="queued", failure_reason="device_lacks_mms")
                return
        self._r.jobs.set_state(j.id, "expired", now, expect="queued", failure_reason="ttl")

    def expire_sweep(self, now: int) -> None:
        # queued jobs of locked-out owners are failed, never rung or leased
        for a in self._r.accounts.list_all():
            if a.status == "active":
                continue
            for d in self._r.devices.list_for_account(a.id):
                for j in self._r.jobs.list_queued_for_device(d.id):
                    self._r.jobs.set_state(j.id, "failed", now, expect="queued",
                                           failure_reason="owner_disabled")
        for j in self._r.jobs.list_stale_queued(now, self._settings.job_ttl_s):
            self._expire_stale(j, now)
        # A lapsed lease means the phone may or may not have sent: unknown, never retried.
        for j in self._r.jobs.list_expired_leases(now):
            if self._r.jobs.set_state(j.id, "unknown", now, expect="leased",
                                      failure_reason="lease_expired"):
                log.warning("job %s lease expired -> unknown", j.id)
