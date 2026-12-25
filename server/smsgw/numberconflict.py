"""What happens after a refused number conflict (Task 74b, the user's design for final-review-phoneauth.md H2/M1).

A phone number (a SIM number a phone reports, or the account mobile field) and a phone (its ``hardware_id``) are registered on
ONE account at a time; the repositories refuse the write (``NumberConflict``, see ``db/sql_numbers.py``). This service then:

1. writes an admin audit entry ``device.number_conflict`` (actor = the attempting account; target = the holding device, or the
   holding account when the number is its mobile field; detail = ids and codes only, never the number or a name) and a WARNING
   log line ``number conflict: attempting_account=<id8> holding_account=<id8>``;
2. flags the holding device(s) (``devices.number_alert_ts``: the owner's Devices page shows a one-line alert until dismissed);
3. rings the holding account's active device(s) with a ``notice`` doorbell ``{kind: number_conflict, ts}``, at most once per
   (holding account, attempting account) per 24 h (``number_notices``), on a background thread (never inside the request).

A heartbeat repeats its SIM list every interval, so a heartbeat conflict (the number is withheld, the heartbeat succeeds) is
audited, flagged and rung only when the 24 h notice slot is free; the other repeats are an INFO line.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Iterable

log = logging.getLogger(__name__)

NOTICE_WINDOW_S = 24 * 3600
ACTION = "device.number_conflict"
SOURCES = ("pairing", "heartbeat", "mobile")


class NumberConflictService:
    def __init__(self, repos, bell, audit, now: Callable[[], float] = time.time, *, devsvc=None, max_workers: int = 2):
        self._r, self._bell, self._audit, self._now = repos, bell, audit, now
        self.devsvc = devsvc
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="smsgw-notice")
        self._futures: set[Future] = set()
        self._flock = threading.Lock()

    def refused(self, attempting_account_id: str, holders: Iterable, source: str) -> None:
        """Never raises: the refusal itself is already decided and answered."""
        for h in holders:
            try:
                self._one(attempting_account_id, h, source)
            except Exception as e:  # noqa: BLE001
                log.error("number conflict: follow-up failed: %s", e.__class__.__name__)

    def _one(self, attempting: str, h, source: str) -> None:
        now = int(self._now())
        notify = self._r.number_notices.claim(h.account_id, attempting, now, NOTICE_WINDOW_S)
        if source == "heartbeat" and not notify:
            log.info("number conflict (repeat, withheld): attempting_account=%s holding_account=%s source=heartbeat",
                     attempting[:8], h.account_id[:8])
            return
        devices = self._holding_devices(h)
        ring_to = [d for d in devices if d.status == "active"] if notify else []
        # notice: queued (rung on the background thread) | none (no active phone, or push not configured) | rate_limited
        notice = "rate_limited" if not notify else ("queued" if ring_to and self._bell.configured() else "none")
        target = ("device", h.device_ids[0]) if h.device_ids else ("account", h.account_id)
        self._audit.record(attempting, ACTION, target[0], target[1],
                           f"holding_account={h.account_id} source={source} via={h.via} notice={notice}")
        log.warning("number conflict: attempting_account=%s holding_account=%s source=%s via=%s",
                    attempting[:8], h.account_id[:8], source, h.via)
        self._r.devices.set_number_alert([d.id for d in devices], now)
        if self.devsvc is not None:
            for d in devices:
                self.devsvc.publish_updated(d.id)
        if notice == "queued":
            self._submit(self._ring, ring_to, now)

    def _holding_devices(self, h) -> list:
        if h.device_ids:
            found = (self._r.devices.get(i) for i in h.device_ids)
            return [d for d in found if d is not None and d.account_id == h.account_id and d.status != "revoked"]
        return [d for d in self._r.devices.list_for_account(h.account_id) if d.status != "revoked"]

    def _ring(self, devices, ts: int) -> None:
        for d in devices:
            try:
                self._bell.ring(d, "notice", f"notice-{uuid.uuid4().hex}", extra={"kind": "number_conflict", "ts": ts})
            except Exception as e:  # noqa: BLE001
                log.warning("number conflict: notice ring failed: %s", e.__class__.__name__)

    # ---- background rings (like phoneauth) ----
    def _submit(self, fn, *a) -> None:
        f = self._pool.submit(fn, *a)
        with self._flock:
            self._futures.add(f)
        f.add_done_callback(self._done)

    def _done(self, f: Future) -> None:
        with self._flock:
            self._futures.discard(f)

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Tests: wait until every queued notice ring has been sent."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._flock:
                pending = list(self._futures)
            if not pending:
                return True
            for f in pending:
                try:
                    f.result(timeout=max(0.0, end - time.monotonic()))
                except Exception:  # noqa: BLE001
                    pass
        return False
