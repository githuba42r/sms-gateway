"""Rings a device: seals a doorbell payload and sends it over FCM."""
from __future__ import annotations

import base64
import logging
import secrets
from typing import Callable, Literal

from smsgw.crypto.doorbell import seal_doorbell
from smsgw.fcm import FcmResult

log = logging.getLogger(__name__)

RingType = Literal["send", "sync", "ping"]


class DoorbellService:
    def __init__(self, repos, crypto, fcm_provider, settings, events,
                 now: Callable[[], float]):
        self._repos, self._crypto, self._fcm = repos, crypto, fcm_provider
        self._settings, self._events, self._now = settings, events, now

    def configured(self) -> bool:
        return self._fcm.get() is not None

    def ring(self, device, type: RingType, push_id: str) -> FcmResult:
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
        payload = {"v": 1, "type": type, "server_url": self._settings.public_url,
                   "push_id": push_id,
                   "challenge_key": base64.b64encode(secrets.token_bytes(16)).decode()}
        data = seal_doorbell(push_key, push_id, payload)
        result = client.send(device.fcm_token, data)
        if result.status == "unregistered":
            self._handle_unregistered(device)
        elif result.status != "ok":
            log.warning("doorbell: device=%s result=%s", device.id, result.status)
        return result

    def _handle_unregistered(self, device) -> None:
        self._repos.devices.update_status(device.id, "unregistered")
        now = int(self._now())
        failed = 0
        for job in self._repos.jobs.list_queued_for_device(device.id):
            if self._repos.jobs.set_state(job.id, "failed", now, expect="queued",
                                          failure_reason="device_unregistered"):
                failed += 1
        log.warning("doorbell: device=%s unregistered, failed %d queued jobs", device.id, failed)
        try:
            self._events.on_event("device.unregistered",
                                  {"device_id": device.id, "account_id": device.account_id,
                                   "failed_jobs": failed})
        except Exception as e:  # noqa: BLE001
            log.error("doorbell: event sink failed: %s", e.__class__.__name__)
