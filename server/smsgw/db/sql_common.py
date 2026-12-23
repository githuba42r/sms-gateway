"""Shared helpers for the SQL repositories."""
from __future__ import annotations

import dataclasses
import time
import uuid
from typing import Any, Optional, Type, TypeVar

from sqlalchemy import Engine, Table
from sqlalchemy.exc import IntegrityError

from .repos import Conflict

T = TypeVar("T")


def new_id() -> str:
    return uuid.uuid4().hex


def now_s() -> int:
    return int(time.time())


def to_entity(cls: Type[T], row: Any) -> T:
    """Build a dataclass from a Row/RowMapping, ignoring columns the entity lacks."""
    m = row._mapping
    return cls(**{f.name: m[f.name] for f in dataclasses.fields(cls) if f.name in m})  # type: ignore[arg-type]


def to_values(obj: Any, table: Table) -> dict[str, Any]:
    d = dataclasses.asdict(obj)
    return {k: v for k, v in d.items() if k in table.c}


class Base:
    def __init__(self, engine: Engine):
        self.engine = engine

    def _one(self, cls: Type[T], stmt) -> Optional[T]:
        with self.engine.connect() as c:
            row = c.execute(stmt).first()
        return to_entity(cls, row) if row is not None else None

    def _all(self, cls: Type[T], stmt) -> list[T]:
        with self.engine.connect() as c:
            return [to_entity(cls, r) for r in c.execute(stmt)]

    def _exec(self, stmt) -> int:
        with self.engine.begin() as c:
            return c.execute(stmt).rowcount

    def _insert(self, stmt, dup=None) -> None:
        """Insert; only a *unique* violation becomes Conflict.

        ``dup`` is a SELECT that returns a row iff the insert collides with an existing row
        (portable across backends). Any other IntegrityError (FK, NOT NULL) is re-raised as is.
        """
        try:
            with self.engine.begin() as c:
                c.execute(stmt)
        except IntegrityError as e:
            if dup is not None:
                with self.engine.connect() as c:
                    if c.execute(dup).first() is not None:
                        raise Conflict(str(e.orig)) from e
            raise
