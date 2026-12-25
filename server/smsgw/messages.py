"""Inbound/outbound message store: ingest from the phone, read, search and resync.

Bodies and addresses are encrypted with the message row id as AAD. Nothing here logs a body
or a full phone number.
"""
from __future__ import annotations

import base64
import dataclasses
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from .db.repos import Device, Job, Message, Repos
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
# Task 53: an uploaded SENT-box message and a gateway job are "the same text" when device, recipient and body are equal
# and the message time is within this window of the job's created_ts.
OUT_MATCH_WINDOW_MS = 10 * 60 * 1000
OUT_CANDIDATE_LIMIT = 5000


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
    # MMS (kind "mms"): metadata only, the part bytes follow with PUT .../parts/{ordinal}
    kind: str = "sms"
    subject: Optional[str] = None
    participants: Optional[list] = None
    mms_message_id: Optional[str] = None
    parts: Optional[list] = None


@dataclass(frozen=True)
class IngestResult:
    stored: int
    duplicates: int
    matched: int = 0          # outbound uploads skipped because they are the gateway's own job (Task 53)
    deleted: int = 0          # uploads skipped because the user deleted that message from the gateway (Task 55)
    parts_needed: Optional[dict] = None     # MMS: {device_msg_id: [ordinals still to upload]} (None: no MMS item)


@dataclass(frozen=True)
class PlainMessage:
    id: str
    device_id: str
    direction: str
    address: str
    body: str
    sim_subscription_id: Optional[int]
    ts_ms: int
    # Task 53: set only for entries that are gateway-sent jobs (direction "out")
    job_id: Optional[str] = None
    state: Optional[str] = None
    segments_total: int = 0
    segments_sent: int = 0
    segments_delivered: int = 0
    segments_failed: int = 0
    failure_reason: Optional[str] = None
    updated_ts: Optional[int] = None
    kind: str = "sms"                          # MMS: subject / group participants (decrypted)
    subject: Optional[str] = None
    participants: tuple = ()


def pair_one_to_one(pairs):
    """pairs: [(distance, job_id, message_id)] of equal-bodied candidates -> {message_id: job_id}.
    Nearest first; each job and each message is used at most once (ties broken by ids, so it is deterministic)."""
    used_j, used_m, out = set(), set(), {}
    for _, jid, mid in sorted(pairs):
        if jid in used_j or mid in used_m:
            continue
        used_j.add(jid)
        used_m.add(mid)
        out[mid] = jid
    return out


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
    def __init__(self, repos: Repos, crypto, settings, events, doorbell, now: Callable[[], float], *, live=None,
                 mms=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._events, self._bell, self._now = events, doorbell, now
        self._live = live          # LiveHub (Task 48): message.new carries ids only, never bodies or numbers
        self._mms = mms            # MmsService: items with kind "mms" (None = they are refused)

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

    def _body_blind(self, account_id: str, body: str) -> str:
        """Keyed hash of a message body (a deleted job's tombstone matches the phone's upload by it; no content kept)."""
        return self._crypto.blind_index(account_id, "body\x00" + body)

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
        if it.kind not in ("sms", "mms") or (it.kind == "mms" and self._mms is None):
            raise bad("bad_kind")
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
        if it.kind == "mms":
            self._mms.validate_item(i, it, self._participant(i))
        return addr, it.body

    def _participant(self, i: int):
        def canon(raw):
            try:
                return self._canonical(raw, True)
            except MessageError:
                raise MessageError(422, "bad_participants", f"messages[{i}]") from None
        return canon

    def ingest(self, device: Device, items: Sequence[InboundItem]) -> IngestResult:
        if len(items) > MAX_BATCH:
            raise MessageError(422, "too_many_messages", f"max {MAX_BATCH}")
        checked = [self._validate(i, it) for i, it in enumerate(items)]  # all-or-nothing
        stored = dups = matched = tomb = 0
        new_ids: list[str] = []
        needed: Optional[dict] = None
        for n, (it, (addr, body)) in enumerate(zip(items, checked)):
            if it.kind == "mms":       # MMS metadata (spec §3.5): outcome per item + the part ordinals still needed
                out, want, mid = self._mms.ingest(device, it, addr, body, self._blind(device.account_id, addr),
                                                  self._participant(n))
                needed = needed if needed is not None else {}
                needed[it.device_msg_id] = want
                stored, dups = stored + (out == "stored"), dups + (out == "duplicate")
                matched, tomb = matched + (out == "matched"), tomb + (out == "deleted")
                if mid is not None:
                    new_ids.append(mid)
                    if it.direction == "in":
                        self._emit("message.received", {"message_id": mid, "account_id": device.account_id,
                                                        "device_id": device.id,
                                                        "sim_subscription_id": it.sim_subscription_id})
                continue
            if self._r.messages.is_tombstoned(device.id, it.device_msg_id):     # Task 55: deleted from the gateway
                tomb += 1
                continue
            if it.direction == "out" and self._r.messages.get_by_device_msg(device.id, it.device_msg_id) is None:
                if self._matches_job(device, it, addr, body):
                    matched += 1
                    continue
                if self._r.messages.claim_job_tombstone(
                        device.id, self._blind(device.account_id, addr), self._body_blind(device.account_id, body),
                        it.ts_ms, OUT_MATCH_WINDOW_MS, it.device_msg_id):
                    tomb += 1
                    continue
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
        log.info("ingest: device=%s stored=%d duplicates=%d matched=%d deleted=%d", device.id, stored, dups, matched, tomb)
        if stored and self._live is not None:
            from .live import MAX_MESSAGE_IDS
            self._live.publish(device.account_id, "message.new",
                               {"device_id": device.id, "message_ids": new_ids[:MAX_MESSAGE_IDS], "count": stored},
                               device.id)
        return IngestResult(stored, dups, matched, tomb, needed)

    def _matches_job(self, device: Device, it: InboundItem, addr: str, body: str) -> bool:
        """Task 53: is this uploaded outbound text the gateway's own job? Then it is not stored (the job is the entry).

        A re-upload of an already matched device_msg_id is matched again (idempotent). Otherwise the nearest job on the
        same device and recipient, created within OUT_MATCH_WINDOW_MS of the message time, not yet claimed by another upload
        and with an equal body, is claimed with a guarded UPDATE: each job absorbs at most one upload."""
        if self._r.jobs.by_matched_upload(device.id, it.device_msg_id) is not None:
            return True
        blind = self._blind(device.account_id, addr)
        cands = self._r.jobs.unmatched_near(device.account_id, device.id, blind, it.ts_ms, OUT_MATCH_WINDOW_MS)
        near = []
        for j in cands:
            dist = abs(it.ts_ms - j.created_ts * 1000)
            if dist <= OUT_MATCH_WINDOW_MS:
                near.append((dist, j.id, j))
        for _, _, j in sorted(near, key=lambda x: x[:2]):
            try:
                same = self._crypto.decrypt(j.text_enc, j.id.encode()).decode() == body
            except Exception as e:  # noqa: BLE001
                log.error("ingest: unreadable job id=%s: %s", j.id, e.__class__.__name__)
                continue
            if same and self._r.jobs.claim_upload(j.id, it.device_msg_id):
                return True
        return False

    def _emit(self, event: str, payload: dict) -> None:
        try:
            self._events.on_event(event, payload)
        except Exception as e:  # noqa: BLE001
            log.error("messages: event sink failed: %s", e.__class__.__name__)

    # ---- read ----
    def plain(self, m: Message) -> PlainMessage:
        aad = m.id.encode()
        p = PlainMessage(m.id, m.device_id, m.direction,
                         self._crypto.decrypt(m.address_enc, aad).decode(),
                         self._crypto.decrypt(m.body_enc, aad).decode(),
                         m.sim_subscription_id, m.ts_ms)
        if m.kind == "mms" and self._mms is not None:
            p = dataclasses.replace(p, kind="mms", subject=self._mms.subject_of(m),
                                    participants=tuple(self._mms.participants_of(m)))
        return p

    def plain_job(self, j) -> PlainMessage:
        aad = j.id.encode()
        p = PlainMessage(j.id, j.device_id, "out", self._crypto.decrypt(j.to_enc, aad).decode(),
                         self._crypto.decrypt(j.text_enc, aad).decode(), j.sim_subscription_id,
                         j.created_ts * 1000, j.id, j.state, j.segments_total, j.segments_sent,
                         j.segments_delivered, j.segments_failed, j.failure_reason, j.updated_ts)
        if j.kind == "mms" and self._mms is not None:
            p = dataclasses.replace(p, kind="mms", subject=self._mms.subject_of(j))
        return p

    def _hidden_uploads(self, account_id: str, device_id: Optional[str] = None,
                        blind: Optional[str] = None) -> dict[str, Message]:
        return {mid: m for mid, (_, m) in self._hidden_pairs(account_id, device_id, blind).items()}

    def _hidden_pairs(self, account_id: str, device_id: Optional[str] = None,
                      blind: Optional[str] = None) -> dict[str, tuple[str, Message]]:
        """Read-time guard (Task 53) for ``out`` uploads stored before ingest matching existed: the stored messages
        that duplicate an unclaimed job, one message per job (nearest first). {message_id: Message}."""
        pairs, rows = [], {}
        plain_m: dict[str, Optional[str]] = {}
        plain_j: dict[str, Optional[str]] = {}
        for m, j in self._r.messages.out_job_candidates(
                account_id, device_id=device_id, address_blind=blind, window_ms=OUT_MATCH_WINDOW_MS,
                limit=OUT_CANDIDATE_LIMIT):
            try:
                if m.id not in plain_m:
                    plain_m[m.id] = self._crypto.decrypt(m.body_enc, m.id.encode()).decode()
                if j.id not in plain_j:
                    plain_j[j.id] = self._crypto.decrypt(j.text_enc, j.id.encode()).decode()
            except Exception as e:  # noqa: BLE001
                log.error("dedupe: unreadable row: %s", e.__class__.__name__)
                continue
            if plain_m[m.id] == plain_j[j.id]:
                pairs.append((abs(m.ts_ms - j.created_ts * 1000), j.id, m.id))
                rows[m.id] = m
        return {mid: (jid, rows[mid]) for mid, jid in pair_one_to_one(pairs).items()}

    def list_messages(self, account_id: str, *, conversation: Optional[str] = None,
                      device_id: Optional[str] = None, after: Optional[str] = None,
                      limit: int = DEFAULT_PAGE, order: str = "asc") -> tuple[list[PlainMessage], Optional[str]]:
        """One stream of the phone's messages and the gateway's own jobs, ordered by (ts_ms, id); a single keyset
        cursor works across both sources. Duplicate uploads of gateway-sent texts are left out (see _hidden_uploads).
        ``order="desc"`` (Task 54) is the same stream newest first; ``after`` then means "older than this cursor", so the
        newest N entries are one call and ``next_cursor`` walks back in time."""
        if order not in ("asc", "desc"):
            raise MessageError(400, "bad_order")
        desc = order == "desc"
        limit = max(1, min(limit, MAX_PAGE))
        blind = self.conversation_blind(account_id, conversation) if conversation else None
        cur = decode_cursor(after) if after else None
        hidden = self._hidden_uploads(account_id, device_id, blind)
        mrows = self._r.messages.list_page(account_id, address_blind=blind, device_id=device_id, after=cur,
                                           limit=limit + 1 + len(hidden), descending=desc)
        jrows = self._r.jobs.list_page(account_id, address_blind=blind, device_id=device_id, after=cur,
                                       limit=limit + 1, descending=desc)
        merged = sorted([(m.ts_ms, m.id, m) for m in mrows if m.id not in hidden]
                        + [(j.created_ts * 1000, j.id, j) for j in jrows], key=lambda x: x[:2], reverse=desc)
        more = len(merged) > limit
        page = merged[:limit]
        nxt = encode_cursor(page[-1][0], page[-1][1]) if more else None
        return [self.plain_job(x) if isinstance(x, Job) else self.plain(x) for _, _, x in page], nxt

    def delete(self, account_id: str, entry_id: str) -> dict:
        """Task 55: deletes one entry of the merged stream (a stored phone message or a gateway job) from the gateway only;
        the phone's own copy is untouched. Leaves tombstones so re-uploads are ignored. Raises MessageError 404
        ``not_found`` (also for another account's id) or 409 ``not_deletable`` (job still queued/leased).
        Returns ``{"id","device_id","job_id"?}`` for the live event and the audit entry (no content)."""
        if self._r.messages.get(entry_id) is not None:
            m = self._r.messages.delete_message(account_id, entry_id, int(self._now()))
            if m is None:
                raise MessageError(404, "not_found")
            return self._deleted({"id": m.id, "device_id": m.device_id, "kind": "message"}, account_id)
        j = self._r.jobs.get(entry_id)
        if j is None or j.account_id != account_id:
            raise MessageError(404, "not_found")
        try:
            body = self._crypto.decrypt(j.text_enc, j.id.encode()).decode()
        except Exception as e:  # noqa: BLE001
            log.error("delete: unreadable job id=%s: %s", j.id, e.__class__.__name__)
            raise MessageError(500, "unreadable") from None
        hidden = [mid for mid, (jid, _) in self._hidden_pairs(
            account_id, j.device_id, j.to_blind).items() if jid == j.id]
        status, _ = self._r.messages.delete_job(account_id, j.id, self._body_blind(account_id, body), hidden,
                                                int(self._now()))
        if status == "not_found":
            raise MessageError(404, "not_found")
        if status == "not_deletable":
            raise MessageError(409, "not_deletable", "a message that is still being sent cannot be deleted")
        return self._deleted({"id": j.id, "device_id": j.device_id, "job_id": j.id, "kind": "job"}, account_id)

    def _deleted(self, info: dict, account_id: str) -> dict:
        if self._live is not None:
            payload = {"id": info["id"], "device_id": info["device_id"]}
            if info.get("job_id"):
                payload["job_id"] = info["job_id"]
            self._live.publish(account_id, "message.deleted", payload, info["device_id"])
        return info

    def conversations(self, account_id: str, device_id: Optional[str] = None
                      ) -> tuple[list[dict], bool]:
        """Recipients/senders from messages and jobs, one entry per blind-indexed address (so +61... and 0... are one),
        most recent first. last_ts_ms = max over both sources, count = visible messages + jobs."""
        top = CONVERSATIONS_LIMIT + 1
        cand = {m.address_blind for m, _ in self._r.messages.list_conversations(
            account_id, device_id=device_id, limit=top)}
        cand |= {j.to_blind for j, _ in self._r.jobs.list_conversations(account_id, device_id=device_id, limit=top)}
        mgroups = {m.address_blind: (m, n) for m, n in self._r.messages.list_conversations(
            account_id, device_id=device_id, limit=None, blinds=sorted(cand))}
        jgroups = {j.to_blind: (j, n) for j, n in self._r.jobs.list_conversations(
            account_id, device_id=device_id, limit=None, blinds=sorted(cand))}
        hidden_by: dict[str, list[str]] = {}
        if any(m.direction == "out" for m, _ in mgroups.values()) or jgroups:
            for mid, m in self._hidden_uploads(account_id, device_id).items():
                hidden_by.setdefault(m.address_blind, []).append(mid)
        rows = []
        for b in cand:
            latest, n_m = mgroups.get(b, (None, 0))
            hid = set(hidden_by.get(b, ()))
            if hid and latest is not None:
                n_m -= len(hid)
                latest = next((m for m in self._r.messages.list_conversation(
                    account_id, b, limit=len(hid) + 1, device_id=device_id) if m.id not in hid), None)
            job, n_j = jgroups.get(b, (None, 0))
            if latest is None and job is None:
                continue
            last_ts = max(latest.ts_ms if latest is not None else 0,
                          job.created_ts * 1000 if job is not None else 0)
            # an address seen on a message wins (it may be a free-form sender id); jobs are always E.164
            addr = self.plain(latest).address if latest is not None else self.plain_job(job).address
            rows.append((-last_ts, b, {"address": addr, "last_ts_ms": last_ts, "count": n_m + n_j}))
        rows.sort(key=lambda r: r[:2])
        return [r[2] for r in rows[:CONVERSATIONS_LIMIT]], len(rows) > CONVERSATIONS_LIMIT

    def search(self, account_id: str, q: str, device_id: Optional[str] = None
               ) -> tuple[list[PlainMessage], bool, int]:
        """Returns (results, truncated, skipped_unreadable_rows). Candidates are the phone's messages AND (Task 39) the
        gateway's own jobs of the last SEARCH_WINDOW_DAYS, each source capped at SEARCH_SCAN_LIMIT rows, decrypted
        and matched in memory (body or address, case-insensitive), newest first, at most SEARCH_MAX_RESULTS. A stored
        SENT-box copy of a job (see _hidden_uploads) is left out, the job is the entry."""
        needle = q.casefold()
        since = int(self._now() * 1000) - SEARCH_WINDOW_DAYS * _DAY_MS
        rows = self._r.messages.search_recent(account_id, since, SEARCH_SCAN_LIMIT, device_id)
        jrows = self._r.jobs.search_recent(account_id, -(-since // 1000), SEARCH_SCAN_LIMIT, device_id)
        truncated = len(rows) >= SEARCH_SCAN_LIMIT or len(jrows) >= SEARCH_SCAN_LIMIT
        hidden = self._hidden_uploads(account_id, device_id) if jrows else {}
        merged = sorted([(-m.ts_ms, m.id, m) for m in rows if m.id not in hidden]
                        + [(-j.created_ts * 1000, j.id, j) for j in jrows], key=lambda x: x[:2])
        out: list[PlainMessage] = []
        skipped = 0
        for _, _, x in merged:
            try:
                p = self.plain_job(x) if isinstance(x, Job) else self.plain(x)
            except Exception as e:  # noqa: BLE001
                skipped += 1
                log.error("search: unreadable %s id=%s: %s", "job" if isinstance(x, Job) else "message", x.id,
                          e.__class__.__name__)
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
