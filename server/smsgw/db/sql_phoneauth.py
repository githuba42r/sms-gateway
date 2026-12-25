"""Phone sign-in requests and their per-device targets (spec docs/superpowers/specs/2026-12-25-phone-auth-design.md §8)."""
from __future__ import annotations

from typing import Sequence

from sqlalchemy import and_, delete, func, insert, or_, select, update

from . import schema as s
from .repos import LoginRequest, LoginTarget
from .sql_common import Base, to_values

_R, _T = s.login_requests, s.login_request_targets


class SqlLoginRequestRepo(Base):
    def create(self, req: LoginRequest, targets: Sequence[LoginTarget]) -> list[str]:
        resolved: list[str] = []
        with self.engine.begin() as c:
            # the same statements run for a phantom and a real start (D6): supersede by identifier, never by account
            same = c.execute(select(_R.c.id, _R.c.account_id).where(
                _R.c.ident_bidx == req.ident_bidx, _R.c.status == "pending")).all() if req.ident_bidx else []
            if same:
                c.execute(update(_R).where(_R.c.id.in_([r[0] for r in same]), _R.c.status == "pending")
                          .values(status="superseded"))
                resolved += [r[0] for r in same if r[1] is not None]
            # one ringing request per account: retire the other identifiers' requests on the phones only (the lookup also
            # runs, matching nothing, for a phantom so both paths do the same database work)
            retire = [r[0] for r in c.execute(select(_R.c.id).where(
                _R.c.account_id == (req.account_id or "0" * 32), _R.c.status == "pending"))]
            if retire:
                c.execute(update(_T).where(_T.c.request_id.in_(retire), _T.c.used.is_(False)).values(used=True))
                resolved += retire
            c.execute(insert(_R).values(**to_values(req, _R)))
            for t in targets:
                c.execute(insert(_T).values(**to_values(t, _T)))
        return resolved

    def get(self, request_id):
        return self._one(LoginRequest, select(_R).where(_R.c.id == request_id))

    def transition(self, request_id, expect, new, **values) -> bool:
        return self._exec(update(_R).where(_R.c.id == request_id, _R.c.status.in_(list(expect)))
                          .values(status=new, **values)) == 1

    def ring(self, request_id, now, cooldown_s, max_rings) -> bool:
        return self._exec(update(_R).where(
            _R.c.id == request_id, _R.c.status == "pending", _R.c.expires_ts > now, _R.c.rings < max_rings,
            or_(_R.c.last_ring_ts.is_(None), _R.c.last_ring_ts <= now - cooldown_s))
            .values(rings=_R.c.rings + 1, last_ring_ts=now)) == 1

    def target(self, request_id, device_id):
        return self._one(LoginTarget, select(_T).where(_T.c.request_id == request_id, _T.c.device_id == device_id))

    def targets(self, request_id):
        return self._all(LoginTarget, select(_T).where(_T.c.request_id == request_id).order_by(_T.c.device_id))

    def mark_target_used(self, request_id, device_id) -> bool:
        return self._exec(update(_T).where(_T.c.request_id == request_id, _T.c.device_id == device_id,
                                           _T.c.used.is_(False)).values(used=True)) == 1

    def pending_for_device(self, device_id, now):
        return self._all(LoginRequest, select(_R).select_from(_R.join(_T, _T.c.request_id == _R.c.id)).where(
            _T.c.device_id == device_id, _T.c.used.is_(False), _R.c.status == "pending", _R.c.expires_ts > now)
            .order_by(_R.c.created_ts))

    def count_recent(self, account_id, since):
        with self.engine.connect() as c:
            rings = c.execute(select(func.coalesce(func.sum(_R.c.rings), 0)).where(
                _R.c.account_id == account_id, _R.c.created_ts >= since)).scalar_one()
            refusals = c.execute(select(func.count()).select_from(_R).where(
                _R.c.account_id == account_id, _R.c.status == "denied", _R.c.decided_ts >= since)).scalar_one()
        return int(rings), int(refusals)

    def count_pending(self, now) -> int:
        with self.engine.connect() as c:
            return int(c.execute(select(func.count()).select_from(_R).where(
                and_(_R.c.status == "pending", _R.c.expires_ts > now))).scalar_one())

    def purge_before(self, ts) -> int:
        return self._exec(delete(_R).where(_R.c.created_ts < ts))
