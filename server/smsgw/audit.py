"""Admin audit trail. Entries say who did what to what; they never carry secrets, setting values or content."""
from __future__ import annotations

import logging
import re
import time
from typing import Callable, Optional

from .db.repos import AuditEntry, AuditRepo
from .db.sql_common import new_id

log = logging.getLogger("smsgw.audit")
_SAFE = re.compile(r"[^A-Za-z0-9_.,:;=@* \-]")


class AuditLog:
    def __init__(self, repo: AuditRepo, now: Callable[[], float] = time.time):
        self._repo, self._now = repo, now

    def prepare(self, actor_id: Optional[str], action: str, target_type: Optional[str] = None,
                target_id: Optional[str] = None, detail: Optional[str] = None) -> AuditEntry:
        """Builds the (sanitised) entry without storing it, so a repository can write it in the SAME transaction as
        the action. ``detail`` is a short fixed description (e.g. the NAMES of changed fields, or a username):
        callers must never pass secrets or setting values. It is stripped to a conservative character set and
        truncated as a second line of defence."""
        d = _SAFE.sub("", detail)[:500] if detail else None
        return AuditEntry(id=new_id(), ts=int(self._now()), action=action[:48], actor_id=actor_id,
                          target_type=target_type, target_id=target_id[:64] if target_id else None, detail=d)

    @staticmethod
    def note(e: AuditEntry) -> None:
        log.info("audit %s actor=%s target=%s:%s", e.action, e.actor_id, e.target_type, e.target_id)

    def record(self, actor_id: Optional[str], action: str, target_type: Optional[str] = None,
               target_id: Optional[str] = None, detail: Optional[str] = None) -> None:
        e = self.prepare(actor_id, action, target_type, target_id, detail)
        self._repo.add(e)
        self.note(e)

    def list(self, **kw) -> list[dict]:
        return [{"id": e.id, "ts": e.ts, "actor_id": e.actor_id, "action": e.action,
                 "target_type": e.target_type, "target_id": e.target_id, "detail": e.detail}
                for e in self._repo.list(**kw)]
