"""Periodic contacts refresh (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §8.1).

The server keeps each phone's synced book; this job asks a phone for a fresh snapshot by ringing the existing ``contacts``
doorbell when its last completed sync is older than ``CONTACTS_REFRESH_S`` (default 21600 = 6 h, ``0`` = off). Rules:

* only ``active`` devices with an FCM token, of ``active`` accounts, that completed a contacts sync before (a phone without the
  permission never uploads, so it is never rung; "forget contacts" deletes the sync state, so it stops the rings too);
* due when ``last_complete_ts + interval + jitter(device) <= now``; the jitter is a fixed per-device offset in
  ``[0, min(interval / 10, 1800))`` s (a hash of the device id), so phones that synced together are not rung together;
* at most one ring per interval per device and none while one is outstanding: ``contact_syncs.refresh_ring_ts`` is claimed
  (compare-and-set) before ringing, also when the ring then fails (a phone that never answers is asked once per interval), and a
  successful ring from the web (``POST /api/v1/devices/{id}/contacts/sync``) sets it too. A snapshot upload that is under way
  (started after the last completed one, last page less than an hour ago) is not interrupted;
* at most ``BATCH`` rings per run, within ``BUDGET_S``; the rest stays due for the next run (every ``EVERY_S``);
* nothing when push (FCM) is not configured.

Logs carry counts only (and the doorbell's own content-free device/type line): never a name, a number or a contact id."""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Callable

log = logging.getLogger(__name__)

BATCH = 25                 # rings per run
SCAN = 4 * BATCH           # candidates read per run (some may still be inside their jitter)
BUDGET_S = 10.0
EVERY_S = 60               # the scheduler runs this at most once a minute
JITTER_FRACTION = 0.1
JITTER_MAX_S = 1800
UPLOAD_STALL_S = 3600      # an unfinished snapshot whose last page is older than this is stalled: ring anyway


def jitter_s(device_id: str, interval_s: int) -> float:
    """The device's fixed offset in [0, min(interval * JITTER_FRACTION, JITTER_MAX_S))."""
    span = min(interval_s * JITTER_FRACTION, JITTER_MAX_S)
    frac = int.from_bytes(hashlib.sha256(b"smsgw/contacts-refresh\x00" + device_id.encode()).digest()[:4], "big") / 2 ** 32
    return frac * span


class ContactRefresh:
    def __init__(self, repos, contacts, interval_s: int, *, clock: Callable[[], float] = time.time):
        self._r, self._contacts, self.interval_s, self._clock = repos, contacts, int(interval_s), clock

    @property
    def enabled(self) -> bool:
        return self.interval_s > 0

    def run(self, now: float) -> dict:
        """One pass; returns the counts it logged ({due, rang, failed})."""
        out = {"due": 0, "rang": 0, "failed": 0}
        if not self.enabled or not self._contacts.push_configured():
            return out
        now_i, iv = int(now), self.interval_s
        start = self._clock()
        for st in self._r.contacts.refresh_candidates(now_i - iv, now_i - iv, SCAN):
            if out["due"] >= BATCH or self._clock() - start >= BUDGET_S:
                break                                   # the rest stays due for the next run
            if st.last_complete_ts + iv + jitter_s(st.device_id, iv) > now:
                continue
            if st.started_ts > st.last_complete_ts and now - st.updated_ts < UPLOAD_STALL_S:
                continue                                # a snapshot is being uploaded right now
            if not self._r.contacts.claim_refresh_ring(st.device_id, now_i, now_i - iv):
                continue                                # rung meanwhile (another ring)
            device = self._r.devices.get(st.device_id)
            if device is None or device.status != "active":
                continue
            out["due"] += 1
            try:
                res = self._contacts.ring(device, note=False)
                ok = res.status == "ok"
            except Exception as e:  # noqa: BLE001  (type only)
                log.error("contacts refresh: ring failed: %s", e.__class__.__name__)
                ok = False
            out["rang" if ok else "failed"] += 1
        if out["due"]:
            log.info("contacts refresh: due=%d rang=%d failed=%d", out["due"], out["rang"], out["failed"])
        return out
