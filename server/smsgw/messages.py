"""Inbound/outbound message store: ingest from the phone, read, search and resync.

Bodies and addresses are encrypted with the message row id as AAD. Nothing here logs a body
or a full phone number.
"""
from __future__ import annotations

import base64
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from .db.repos import Device, Message, Repos
from .phone import normalise_number

log = logging.getLogger(__name__)

MAX_BATCH = 100
MAX_BODY_CHARS = 5000
MAX_DEVICE_MSG_ID = 128
SEARCH_WINDOW_DAYS = 90
SEARCH_MAX_RESULTS = 100
SEARCH_SCAN_LIMIT = 5000
DEFAULT_PAGE = 50
MAX_PAGE = 200
CONVERSATIONS_LIMIT = 100
MAX_SENDER_CHARS = 64
MAX_QUERY_CHARS = 200
MAX_TS_MS = 2 ** 53
MAX_SIM_ID = 2 ** 31 - 1
_E164 = re.compile(r"^\+[0-9]+$")
_DAY_MS = 86_400_000


class MessageError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


@dataclass(frozen=True)
class InboundItem:
    device_msg_id: str
    direction: str
    address: str
    body: str
    sim_subscription_id: Optional[int]
    ts_ms: int


@dataclass(frozen=True)
class IngestResult:
    stored: int
    duplicates: int


@dataclass(frozen=True)
class PlainMessage:
    id: str
    device_id: str
    direction: str
    address: str
    body: str
    sim_subscription_id: Optional[int]
    ts_ms: int


def encode_cursor(ts_ms: int, mid: str) -> str:
    return base64.urlsafe_b64encode(f"{ts_ms}:{mid}".encode()).decode().rstrip("=")


def decode_cursor(c: str) -> tuple[int, str]:
    try:
        ts, mid = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode().split(":", 1)
        if not mid:
            raise ValueError
        if not 0 <= int(ts) <= MAX_TS_MS:
            raise ValueError
        return int(ts), mid
    except Exception:  # noqa: BLE001
        raise MessageError(400, "bad_cursor") from None


class MessageService:
    def __init__(self, repos: Repos, crypto, settings, events, doorbell, now: Callable[[], float], *, live=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._events, self._bell, self._now = events, doorbell, now
        self._live = live          # LiveHub (Task 48): message.new carries ids only, never bodies or numbers

    # ---- addresses ----
    def _canonical(self, raw, allow_free: bool, status: int = 422) -> str:
        """E.164 for numbers. For inbound, any other printable id of 1-64 chars (alphanumeric
        sender ids, short codes) is accepted as-is."""
        if not isinstance(raw, str) or not raw.strip():
            raise MessageError(status, "bad_address")
        try:
            return normalise_number(raw, self._settings.default_region)
        except ValueError:
            v = raw.strip()
            if (allow_free and len(v) <= MAX_SENDER_CHARS
                    and not any(unicodedata.category(c) == "Cc" for c in v)):
                return v
            raise MessageError(status, "bad_address") from None

    def _blind(self, account_id: str, address: str) -> str:
        key = address if _E164.match(address) else address.lower()
        return self._crypto.blind_index(account_id, key)

    def conversation_blind(self, account_id: str, raw: str) -> str:
        return self._blind(account_id, self._canonical(raw, True, 400))

    # ---- ingest ----
    def _validate(self, i: int, it: InboundItem) -> tuple[str, str]:
        def bad(code):
            return MessageError(422, code, f"messages[{i}]")
        if not isinstance(it.device_msg_id, str) or not 1 <= len(it.device_msg_id) <= MAX_DEVICE_MSG_ID:
            raise bad("bad_device_msg_id")
        if it.direction not in ("in", "out"):
            raise bad("bad_direction")
        if not isinstance(it.body, str) or len(it.body) > MAX_BODY_CHARS:
            raise bad("bad_body")
        if isinstance(it.ts_ms, bool) or not isinstance(it.ts_ms, int) or not 0 <= it.ts_ms <= MAX_TS_MS:
            raise bad("bad_ts")
        sim = it.sim_subscription_id
        if sim is not None and (isinstance(sim, bool) or not isinstance(sim, int)
                                    or not -MAX_SIM_ID <= sim <= MAX_SIM_ID):
            raise bad("bad_sim")
        try:
            addr = self._canonical(it.address, it.direction == "in")
        except MessageError as e:
            raise bad(e.code) from None
        return addr, it.body

    def ingest(self, device: Device, items: Sequence[InboundItem]) -> IngestResult:
        if len(items) > MAX_BATCH:
            raise MessageError(422, "too_many_messages", f"max {MAX_BATCH}")
        checked = [self._validate(i, it) for i, it in enumerate(items)]  # all-or-nothing
        stored = dups = 0
        new_ids: list[str] = []
        for it, (addr, body) in zip(items, checked):
            mid = uuid.uuid4().hex
            aad = mid.encode()
            new = self._r.messages.insert_if_new(
                device.id, it.device_msg_id, account_id=device.account_id, direction=it.direction,
                address_enc=self._crypto.encrypt(addr.encode(), aad),
                address_blind=self._blind(device.account_id, addr),
                body_enc=self._crypto.encrypt(body.encode(), aad), ts_ms=it.ts_ms,
                sim_subscription_id=it.sim_subscription_id, message_id=mid)
            if not new:
                dups += 1
                continue
            stored += 1
            new_ids.append(mid)
            if it.direction == "in":
                self._emit("message.received", {"message_id": mid, "account_id": device.account_id,
                                                "device_id": device.id,
                                                "sim_subscription_id": it.sim_subscription_id})
        log.info("ingest: device=%s stored=%d duplicates=%d", device.id, stored, dups)
        if stored and self._live is not None:
            from .live import MAX_MESSAGE_IDS
            self._live.publish(device.account_id, "message.new",
                               {"device_id": device.id, "message_ids": new_ids[:MAX_MESSAGE_IDS], "count": stored},
                               device.id)
        return IngestResult(stored, dups)

    def _emit(self, event: str, payload: dict) -> None:
        try:
            self._events.on_event(event, payload)
        except Exception as e:  # noqa: BLE001
            log.error("messages: event sink failed: %s", e.__class__.__name__)

    # ---- read ----
    def plain(self, m: Message) -> PlainMessage:
        aad = m.id.encode()
        return PlainMessage(m.id, m.device_id, m.direction,
                            self._crypto.decrypt(m.address_enc, aad).decode(),
                            self._crypto.decrypt(m.body_enc, aad).decode(),
                            m.sim_subscription_id, m.ts_ms)

    def list_messages(self, account_id: str, *, conversation: Optional[str] = None,
                      device_id: Optional[str] = None, after: Optional[str] = None,
                      limit: int = DEFAULT_PAGE) -> tuple[list[PlainMessage], Optional[str]]:
        limit = max(1, min(limit, MAX_PAGE))
        blind = self.conversation_blind(account_id, conversation) if conversation else None
        cur = decode_cursor(after) if after else None
        rows = self._r.messages.list_page(account_id, address_blind=blind, device_id=device_id,
                                          after=cur, limit=limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = encode_cursor(rows[-1].ts_ms, rows[-1].id) if more else None
        return [self.plain(m) for m in rows], nxt

    def conversations(self, account_id: str, device_id: Optional[str] = None
                      ) -> tuple[list[dict], bool]:
        rows = self._r.messages.list_conversations(
            account_id, device_id=device_id, limit=CONVERSATIONS_LIMIT + 1)
        out = [{"address": self.plain(m).address, "last_ts_ms": m.ts_ms, "count": n}
               for m, n in rows[:CONVERSATIONS_LIMIT]]
        return out, len(rows) > CONVERSATIONS_LIMIT

    def search(self, account_id: str, q: str, device_id: Optional[str] = None
               ) -> tuple[list[PlainMessage], bool, int]:
        """Returns (results, truncated, skipped_unreadable_rows)."""
        needle = q.casefold()
        since = int(self._now() * 1000) - SEARCH_WINDOW_DAYS * _DAY_MS
        rows = self._r.messages.search_recent(account_id, since, SEARCH_SCAN_LIMIT, device_id)
        truncated = len(rows) >= SEARCH_SCAN_LIMIT
        out: list[PlainMessage] = []
        skipped = 0
        for m in rows:
            try:
                p = self.plain(m)
            except Exception as e:  # noqa: BLE001
                skipped += 1
                log.error("search: unreadable message id=%s: %s", m.id, e.__class__.__name__)
                continue
            if needle in p.body.casefold() or needle in p.address.casefold():
                if len(out) == SEARCH_MAX_RESULTS:
                    return out, True, skipped
                out.append(p)
        return out, truncated or skipped > 0, skipped

    # ---- resync ----
    def push_configured(self) -> bool:
        return self._bell.configured()

    def resync(self, device: Device):
        """Ring a ``sync`` doorbell; returns the FcmResult."""
        return self._bell.ring(device, "sync", f"sync-{uuid.uuid4().hex}")

    def sync_cursor(self, device: Device) -> Optional[int]:
        return self._r.messages.max_device_ts(device.id)
