"""Background maintenance: doorbell retries, expiry, probe/offline sweeps, webhook delivery, the periodic contacts refresh.

Only one scheduler acts at a time across processes: a lease row in the settings table
(``holder|expiry``, expiry a float) is taken with compare-and-set, TTL 45 s. The lease is renewed
before every step (relative to the clock at renewal, not at tick start); if renewal fails the
rest of the tick is abandoned. Long steps are budgeted so they end well inside the lease.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Callable, Optional

log = logging.getLogger(__name__)

LEASE_KEY = "scheduler_lease"
LEASE_TTL_S = 45
LEASE_SAFETY_S = 10          # a step must finish this long before the lease would lapse
TICK_S = 15
PRUNE_EVERY_S = 3600
MMS_SWEEP_EVERY_S = 600      # expired staged MMS uploads + orphan blobs (spec §3.1, §3.6)
CONTACTS_REFRESH_EVERY_S = 60  # periodic contacts doorbell (contactrefresh.py; its own interval is CONTACTS_REFRESH_S)
DOORBELL_BUDGET_S = 20
DOORBELL_MAX_JOBS = 100
ATTEMPT_ALLOWANCE_S = 15     # one webhook attempt may overrun the batch budget by this much


def _parse(value: Optional[str]) -> tuple[Optional[str], float]:
    if not value:
        return None, 0.0
    holder, _, exp = value.partition("|")
    try:
        return holder, float(exp)
    except ValueError:
        return holder, 0.0


class LeaseLost(Exception):
    pass


class Scheduler:
    def __init__(self, jobs, devices, webhooks, settings_repo, clock: Callable[[], float] = time.time,
                 *, holder: Optional[str] = None, mail=None, housekeeping=None, mms=None, phoneauth=None,
                 contacts_refresh=None):
        self._jobs, self._devices, self._hooks = jobs, devices, webhooks
        self._refresh, self._last_refresh = contacts_refresh, None
        self._phoneauth = phoneauth
        self._mail, self._housekeeping = mail, housekeeping
        self._mms, self._last_mms_sweep = mms, None
        self._settings, self._clock = settings_repo, clock
        self.holder = holder or uuid.uuid4().hex
        self._last_prune: Optional[float] = None
        self._expiry = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ---- lease ----
    def _renew(self, now: float) -> bool:
        """Take or extend the lease to ``now + TTL``; False if someone else holds it."""
        cur = self._settings.get(LEASE_KEY)
        holder, exp = _parse(cur)
        if cur is not None and holder != self.holder and exp > now:
            return False
        new_exp = now + LEASE_TTL_S
        if not self._settings.compare_and_set(LEASE_KEY, cur, f"{self.holder}|{new_exp:.3f}"):
            return False
        self._expiry = new_exp
        return True

    # ---- work ----
    def _step(self, name: str, fn) -> None:
        try:
            fn()
        except LeaseLost:
            raise
        except Exception as e:  # noqa: BLE001  (type only: messages may carry user data)
            log.error("scheduler: step %s failed: %s", name, e.__class__.__name__)

    def tick(self, now: Optional[float] = None) -> bool:
        """One maintenance pass; False if another scheduler holds the lease (or it was lost)."""
        t0 = self._clock()
        now = t0 if now is None else now

        def cur() -> float:        # "now" as the tick progresses, on the injected clock
            return now + (self._clock() - t0)

        held = False

        def step(name, fn):
            nonlocal held
            try:
                ok = self._renew(cur())
            except Exception as e:  # noqa: BLE001
                log.error("scheduler: lease failed: %s", e.__class__.__name__)
                ok = False
            if not ok:
                raise LeaseLost(name)
            held = True
            self._step(name, fn)

        try:
            step("doorbell", lambda: self._doorbells(cur))
            step("expire", lambda: self._jobs.expire_sweep(int(cur())))
            step("probes", lambda: self._devices.sweep_probes(cur()))
            step("offline", lambda: self._devices.sweep_offline(cur()))
            step("webhooks", lambda: self._deliver(cur))
            if self._mail is not None:
                step("outbox", lambda: self._send_outbox(cur))
            if (self._refresh is not None and self._refresh.enabled
                    and (self._last_refresh is None or cur() - self._last_refresh >= CONTACTS_REFRESH_EVERY_S)):
                self._last_refresh = cur()
                step("contacts_refresh", lambda: self._refresh.run(cur()))
            if self._mms is not None and (self._last_mms_sweep is None
                                          or cur() - self._last_mms_sweep >= MMS_SWEEP_EVERY_S):
                self._last_mms_sweep = cur()
                step("mms_sweep", lambda: self._mms.sweep(cur()))
            if self._last_prune is None or cur() - self._last_prune >= PRUNE_EVERY_S:
                self._last_prune = cur()
                step("prune", lambda: self._hooks.prune_deliveries(cur()))
                if self._housekeeping is not None:
                    step("purge_accounts", lambda: self._housekeeping.purge_unverified(cur()))
                if self._phoneauth is not None:          # phone sign-in requests are purged 24 h after creation
                    step("purge_login_requests", lambda: self._phoneauth.purge(cur()))
        except LeaseLost as e:
            if not held:
                return False                    # another scheduler is active: normal
            log.warning("scheduler: lease lost before step %s; abandoning tick", e)
            return False
        return True

    def _doorbells(self, cur) -> None:
        start = self._clock()
        for n, job in enumerate(self._jobs.due_for_doorbell(int(cur()))):
            if n >= DOORBELL_MAX_JOBS or self._clock() - start >= DOORBELL_BUDGET_S:
                break                            # the rest stays due for the next tick
            self._step("doorbell_retry", lambda j=job: self._jobs.retry_doorbell(j.id, int(cur())))

    def _deliver(self, cur) -> None:
        # stay inside the lease: leave the safety margin and room for one overrunning attempt
        budget = self._expiry - cur() - LEASE_SAFETY_S - ATTEMPT_ALLOWANCE_S
        if budget > 0:
            self._hooks.deliver_due(cur(), budget)

    def _send_outbox(self, cur) -> None:
        budget = self._expiry - cur() - LEASE_SAFETY_S - ATTEMPT_ALLOWANCE_S
        if budget > 0:
            self._mail.deliver_due(cur(), budget)

    # ---- thread ----
    def start(self, interval_s: float = TICK_S) -> None:
        if self._thread is not None:
            return

        def run():
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(interval_s)

        self._thread = threading.Thread(target=run, name="smsgw-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread (waits up to 5 s) and release the lease if we hold it."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            cur = self._settings.get(LEASE_KEY)
            if _parse(cur)[0] == self.holder:
                self._settings.compare_and_set(LEASE_KEY, cur, f"{self.holder}|0")
        except Exception as e:  # noqa: BLE001
            log.error("scheduler: lease release failed: %s", e.__class__.__name__)
