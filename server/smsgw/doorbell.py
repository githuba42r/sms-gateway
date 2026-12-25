"""Rings a device: seals a doorbell payload and sends it over FCM."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from typing import Callable, Literal, Optional

from smsgw.crypto.doorbell import seal_doorbell
from smsgw.fcm import FcmResult

log = logging.getLogger(__name__)

RingType = Literal["send", "sync", "ping", "contacts", "contacts_apply", "unpair", "auth", "auth_resolved", "notice"]
# fields a caller may add to the payload (phone sign-in); the base fields can never be overridden
EXTRA_FIELDS = {"auth": ("rid", "ts", "aid", "n", "st", "exp", "m"), "auth_resolved": ("rid",),
                "notice": ("kind", "ts")}      # Task 74b: an information notice to the phone (kind number_conflict)

# Task 66 (M1): the doorbell IV is HMAC(push_key, push_id)[:12] and the send doorbell's retries reuse push_id = job id, so
# the sealed plaintext must be a pure function of (push_key, push_id): a fresh random challenge_key per ring encrypted
# different plaintexts under one key+IV (AES-GCM nonce reuse: keystream and GHASH-key recovery, forgeable doorbells).
# challenge_key keeps its format (base64 of 16 bytes); the phone parses it but never uses its value.
_CHALLENGE_DOMAIN = b"smsgw/doorbell/challenge_key/v1\x00"


def derive_challenge_key(push_key: bytes, push_id: str) -> str:
    """Deterministic ``challenge_key`` for a doorbell: base64(HMAC-SHA256(push_key, domain || push_id)[:16]). The domain
    separator keeps it independent of the IV, which is HMAC(push_key, push_id)[:12] over the bare push_id."""
    return base64.b64encode(hmac.new(push_key, _CHALLENGE_DOMAIN + push_id.encode(), hashlib.sha256).digest()[:16]).decode()


class DoorbellService:
    def __init__(self, repos, crypto, fcm_provider, settings, events,
                 now: Callable[[], float]):
        self._repos, self._crypto, self._fcm = repos, crypto, fcm_provider
        self._settings, self._events, self._now = settings, events, now

    def configured(self) -> bool:
        return self._fcm.get() is not None

    def ring(self, device, type: RingType, push_id: str, extra: Optional[dict] = None) -> FcmResult:
        owner = self._repos.accounts.get(device.account_id)
        if owner is None or owner.status != "active":
            return FcmResult("invalid", "owner_inactive")      # never wake a phone for a disabled owner
        if device.status == "blocked":
            return FcmResult("invalid", "device_blocked")        # an admin blocked it: never wake it
        client = self._fcm.get()
        if client is None:
            return FcmResult("not_configured")
        if not device.fcm_token or not device.push_key_enc:
            return FcmResult("invalid", "device_not_pushable")
        try:
            push_key = self._crypto.decrypt(device.push_key_enc, device.id.encode())
        except Exception as e:  # noqa: BLE001
            log.error("doorbell: device=%s push key unreadable: %s", device.id, e.__class__.__name__)
            return FcmResult("invalid", "push_key_unreadable")
        # every field is fixed for a given (push_key, push_id): type and push_id by the caller (only "send" reuses an id,
        # the job id; every other type rings with a fresh random id), server_url by the process's PUBLIC_URL
        payload = {"v": 1, "type": type, "server_url": self._settings.public_url,
                   "push_id": push_id, "challenge_key": derive_challenge_key(push_key, push_id)}
        if extra:
            # phone sign-in: the extra fields are fixed by the caller at ring time and the push_id is fresh per ring, so the
            # payload stays a pure function of (push_key, push_id) (D13); unknown or base keys are a programming error
            allowed = EXTRA_FIELDS.get(type, ())
            if any(k not in allowed for k in extra):
                raise ValueError("doorbell extra fields not allowed for this type")
            payload.update(extra)
        data = seal_doorbell(push_key, push_id, payload)
        result = client.send(device.fcm_token, data)
        if result.status == "unregistered":
            if not self._handle_unregistered(device, device.fcm_token):
                # the token changed while FCM was answering (a repair landed): this answer is stale
                return FcmResult("retry", "token_changed")
        if result.status == "ok":
            # Task 57: a content-free trace of every delivered ring (a web Resync left none, so "did it reach FCM?" was unanswerable)
            log.info("doorbell: device=%s type=%s result=ok", device.id, type)
        elif result.status != "unregistered":
            log.warning("doorbell: device=%s type=%s result=%s", device.id, type, result.status)
        return result

    def _handle_unregistered(self, device, sent_token) -> bool:
        """Compare-and-swap: only the token FCM just rejected may flag the device. False = nothing done (a repair
        landed, or the device is blocked/revoked), so queued jobs are left for the next retry on the new token.
        Task 39: the status change and the failure of the queued jobs are ONE transaction, so a repair plus a new job
        landing right after cannot have that new job failed, and no job can stay queued behind the flag (jobs are only
        created for an ``active`` device, under the same row lock)."""
        ids = self._repos.devices.mark_unregistered_and_fail(device.id, sent_token, int(self._now()),
                                                             "device_unregistered")
        if ids is None:
            log.info("doorbell: device=%s unregistered answer ignored (token changed or device not usable)", device.id)
            return False
        self._repos.jobs.announce(ids)
        failed = len(ids)
        log.warning("doorbell: device=%s unregistered, failed %d queued jobs", device.id, failed)
        try:
            self._events.on_event("device.unregistered",
                                  {"device_id": device.id, "account_id": device.account_id,
                                   "failed_jobs": failed})
        except Exception as e:  # noqa: BLE001
            log.error("doorbell: event sink failed: %s", e.__class__.__name__)
        return True
