"""Synced phone contacts (Task 41): snapshot upload from the phone, private read for the owner.

PRIVACY: contacts are the user's third-party personal data. Names and numbers are encrypted at rest (EnvelopeCrypto,
aad = row id) and numbers carry a per-account blind index. Nothing here logs a name, a number or a source id, and no
administrator-facing view reads this module. Audit entries carry counts only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Callable, Optional

from .db.repos import Conflict, Contact, Device, Repos
from .phone import normalise_number

log = logging.getLogger(__name__)

MAX_PAGE_CONTACTS = 500
MAX_BODY_BYTES = 1024 * 1024
MAX_CONTACTS_PER_DEVICE = 20_000
MAX_NUMBERS = 20
MAX_NAME = 200
MAX_NUMBER = 40
MAX_LABEL = 40
MAX_SOURCE_ID = 128
SYNC_ID_MIN, SYNC_ID_MAX = 8, 64
UPLOADS_PER_HOUR = 12          # snapshot uploads (seq 0) per device per hour
PAGES_PER_HOUR = 600           # DoS cap on every page request (a 20 000-contact snapshot is 40 pages)
RING_PER_HOUR = 6
DEFAULT_LIMIT = 500
MAX_LIMIT = 1000
SEARCH_MAX = 50


class ContactError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


@dataclass(frozen=True)
class PlainContact:
    id: str
    device_id: str
    name: str
    numbers: tuple          # of {"number", "label", "valid"}


# ---- matching (the browser ships the same algorithm in contactsmodel.js) ----
def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.casefold().split())


def words(folded: str) -> list[str]:
    return re.findall(r"[^\W_]+", folded)


def digits_of(s: str) -> str:
    return "".join(c for c in s if c.isdigit() and c.isascii())


def match_score(c: PlainContact, q_fold: str, q_tokens: list[str], q_digits: list[str]) -> Optional[int]:
    """0 = every query word prefixes a name word; 1 = name contains the query; 2 = digits are inside a number."""
    name = fold(c.name)
    nw = words(name)
    if q_tokens and all(any(w.startswith(t) for w in nw) for t in q_tokens):
        return 0
    if q_fold and q_fold in name:
        return 1
    if q_digits:
        for n in c.numbers:
            nd = digits_of(n["number"])
            if any(d in nd for d in q_digits):
                return 2
    return None


def query_digits(q: str) -> list[str]:
    """Digits of the query (>= 2), plus the form without a national trunk '0'."""
    d = digits_of(q)
    if len(d) < 2:
        return []
    out = [d]
    if d.startswith("0") and len(d) > 2:
        out.append(d[1:])
    return out


def has_control(s: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cs") for ch in s)


class ContactService:
    def __init__(self, repos: Repos, crypto, settings, bell, audit, now: Callable[[], float], *, live=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._bell, self._audit, self._now = bell, audit, now
        self.on_final = None       # Task 58: callable(device) after a completed snapshot (set by app.py)
        self._live = live          # LiveHub (Task 48): contacts.synced carries the device id, time and count only

    # ---- upload ----
    def _bad(self, code: str, i: Optional[int] = None) -> ContactError:
        return ContactError(422, code, f"contacts[{i}]" if i is not None else "")

    def _number(self, raw: str):
        """(canonical, valid) or None when there is nothing usable (no digits)."""
        try:
            return normalise_number(raw, self._settings.default_region), True
        except ValueError:
            d = digits_of(raw)
            return (d, False) if d else None

    def _parse(self, body: dict):
        sync_id, seq, final, items = (body.get("sync_id"), body.get("seq"), body.get("final"),
                                      body.get("contacts"))
        if (not isinstance(sync_id, str) or not SYNC_ID_MIN <= len(sync_id) <= SYNC_ID_MAX
                or has_control(sync_id) or sync_id != sync_id.strip()):
            raise self._bad("bad_sync_id")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0 or seq > 10 ** 6:
            raise self._bad("bad_seq")
        if not isinstance(final, bool):
            raise self._bad("bad_final")
        if not isinstance(items, list):
            raise self._bad("bad_contacts")
        if len(items) > MAX_PAGE_CONTACTS:
            raise ContactError(422, "too_many_contacts", f"max {MAX_PAGE_CONTACTS} per page")
        parsed: dict[str, tuple[str, list[dict]]] = {}
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                raise self._bad("bad_contact", i)
            cid, name, nums = it.get("id"), it.get("name", ""), it.get("numbers", [])
            if not isinstance(cid, str) or not 1 <= len(cid) <= MAX_SOURCE_ID or has_control(cid):
                raise self._bad("bad_contact_id", i)
            if not isinstance(name, str) or len(name) > MAX_NAME or has_control(name):
                raise self._bad("bad_name", i)
            if not isinstance(nums, list):
                raise self._bad("bad_numbers", i)
            if len(nums) > MAX_NUMBERS:
                raise self._bad("too_many_numbers", i)
            out: list[dict] = []
            seen: set[str] = set()
            for n in nums:
                if not isinstance(n, dict):
                    raise self._bad("bad_number", i)
                raw, label = n.get("number"), n.get("label", "")
                if (not isinstance(raw, str) or not 1 <= len(raw) <= MAX_NUMBER or has_control(raw)
                        or not isinstance(label, str) or len(label) > MAX_LABEL or has_control(label)):
                    raise self._bad("bad_number", i)
                canon = self._number(raw)
                if canon is None or canon[0] in seen:
                    continue                      # no digits at all / identical number on the same contact
                seen.add(canon[0])
                out.append({"number": canon[0], "label": label, "valid": canon[1]})
            parsed[cid] = (name.strip(), out)     # same id twice in a page: the last one wins
        return sync_id, seq, final, parsed

    def upload(self, device: Device, body: dict) -> dict:
        sync_id, seq, final, parsed = self._parse(body)
        now = int(self._now())
        for attempt in (0, 1):
            ids = self._r.contacts.ids_for_sources(device.id, list(parsed))
            rows = []
            for sid, (name, nums) in parsed.items():
                rid = ids.get(sid) or uuid.uuid4().hex
                aad = rid.encode()
                blinds = [self._crypto.blind_index(device.account_id, n["number"]) for n in nums]
                rows.append(Contact(
                    id=rid, account_id=device.account_id, device_id=device.id, source_id=sid, sync_id=sync_id,
                    name_enc=self._crypto.encrypt(name.encode(), aad),
                    numbers_enc=self._crypto.encrypt(json.dumps(nums, separators=(",", ":")).encode(), aad),
                    number_blinds=json.dumps(blinds), updated_ts=now))
            try:
                status, marked, removed = self._r.contacts.apply_page(
                    device.id, device.account_id, sync_id, seq, rows, final, now, MAX_CONTACTS_PER_DEVICE)
                break
            except Conflict:
                if attempt:
                    raise ContactError(409, "conflict", "concurrent upload; retry") from None
        if status == "superseded":
            raise ContactError(409, "sync_superseded", "start a new snapshot with seq 0")
        if status == "too_many":
            raise ContactError(422, "contact_limit_exceeded", f"max {MAX_CONTACTS_PER_DEVICE} contacts per device")
        if final:
            self._audit.record(device.account_id, "contacts.sync", "device", device.id,
                               f"contacts={marked} removed={removed}")
            if self.on_final is not None:
                self.on_final(device)
            if self._live is not None:
                def payload():
                    st = next((x for x in self._r.contacts.sync_states(device.account_id, device.id)
                               if x.device_id == device.id), None)
                    return ({"device_id": device.id, "last_complete_ts": st.last_complete_ts, "count": st.count}
                            if st else None)
                self._live.publish(device.account_id, "contacts.synced", payload, device.id)
        log.info("contacts: device=%s seq=%d stored=%d final=%s", device.id, seq, len(rows), final)
        return {"ok": True, "stored": len(rows), "page_seq": seq}

    # ---- read ----
    def plain(self, c: Contact) -> PlainContact:
        aad = c.id.encode()
        return PlainContact(c.id, c.device_id, self._crypto.decrypt(c.name_enc, aad).decode(),
                            tuple(json.loads(self._crypto.decrypt(c.numbers_enc, aad).decode())))

    @staticmethod
    def pub(c: PlainContact, include_invalid: bool = False) -> Optional[dict]:
        sel = [n for n in c.numbers if include_invalid or n.get("valid")]
        nums = [{"number": n["number"], "label": n.get("label", ""), **({"valid": bool(n.get("valid"))}
                                                                        if include_invalid else {})} for n in sel]
        if not nums:
            return None
        return {"id": c.id, "device_id": c.device_id, "name": c.name, "numbers": nums}

    @staticmethod
    def _enc_cursor(rid: str) -> str:
        return base64.urlsafe_b64encode(rid.encode()).decode().rstrip("=")

    @staticmethod
    def _dec_cursor(c: str) -> str:
        try:
            v = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode()
            if not re.fullmatch(r"[0-9a-f]{32}", v):
                raise ValueError
            return v
        except Exception:  # noqa: BLE001
            raise ContactError(400, "bad_cursor") from None

    def _decrypt(self, rows) -> list[PlainContact]:
        out = []
        for r in rows:
            try:
                out.append(self.plain(r))
            except Exception as e:  # noqa: BLE001
                log.error("contacts: unreadable row id=%s: %s", r.id, e.__class__.__name__)
        return out

    def synced(self, account_id: str, device_id: Optional[str] = None) -> dict:
        return {s.device_id: {"last_complete_ts": s.last_complete_ts, "count": s.count}
                for s in self._r.contacts.sync_states(account_id, device_id)}

    def etag(self, account_id: str, device_id: Optional[str], *params) -> str:
        states = [(s.device_id, s.sync_id, s.started_ts, s.updated_ts, s.last_complete_ts, s.count)
                  for s in self._r.contacts.sync_states(account_id, device_id)]
        h = hashlib.sha256(json.dumps([states, list(params)], default=str).encode()).hexdigest()[:32]
        return f'"{h}"'

    def list(self, account_id: str, *, device_id: Optional[str], after: Optional[str], limit: int,
             include_invalid: bool) -> tuple[list[dict], Optional[str]]:
        limit = max(1, min(limit, MAX_LIMIT))
        cur = self._dec_cursor(after) if after else None
        rows = self._r.contacts.list_page(account_id, device_id=device_id, after=cur, limit=limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        out = [p for p in (self.pub(c, include_invalid) for c in self._decrypt(rows)) if p]
        return out, (self._enc_cursor(rows[-1].id) if more else None)

    def search(self, account_id: str, q: str, *, device_id: Optional[str], include_invalid: bool) -> list[dict]:
        qf = fold(q)
        tokens, digs = qf.split(), query_digits(q)
        scored: list[tuple[int, str, dict]] = []
        after = None
        while True:
            rows = self._r.contacts.list_page(account_id, device_id=device_id, after=after, limit=1000)
            if not rows:
                break
            after = rows[-1].id
            for c in self._decrypt(rows):
                p = self.pub(c, include_invalid)
                if p is None:
                    continue
                visible = PlainContact(c.id, c.device_id, c.name,
                                       tuple(n for n in c.numbers if include_invalid or n.get("valid")))
                sc = match_score(visible, qf, tokens, digs)
                if sc is not None:
                    scored.append((sc, fold(c.name), p))
        scored.sort(key=lambda t: (t[0], t[1], t[2]["id"]))
        return [p for _, _, p in scored[:SEARCH_MAX]]

    # ---- forget / ring ----
    def forget_device(self, device: Device, actor_id: str) -> int:
        n = self._r.contacts.delete_for_device(device.id)
        self._audit.record(actor_id, "contacts.forget", "device", device.id, f"devices=1 contacts={n}")
        self._changed(device.account_id, {"reason": "forgotten", "device_id": device.id}, device.id)
        return n

    def forget_all(self, account_id: str) -> tuple[int, int]:
        devs, n = self._r.contacts.delete_for_account(account_id)
        self._audit.record(account_id, "contacts.forget", "account", account_id, f"devices={devs} contacts={n}")
        self._changed(account_id, {"reason": "forgotten"})
        return devs, n

    def _changed(self, account_id: str, payload: dict, device_id: Optional[str] = None) -> None:
        """Task 61: ``contacts.changed`` {reason, device_id?} (no names or numbers): the pages that show contact names re-read them."""
        if self._live is not None:
            self._live.publish(account_id, "contacts.changed", payload, device_id)

    def push_configured(self) -> bool:
        return self._bell.configured()

    def ring(self, device: Device, *, note: bool = True):
        """Rings the ``contacts`` doorbell. ``note``: a successful ring is recorded as the device's last refresh ring, so the
        periodic refresh (contactrefresh.py) does not ring again within its interval."""
        res = self._bell.ring(device, "contacts", f"contacts-{uuid.uuid4().hex}")
        if note and res.status == "ok":
            try:
                self._r.contacts.note_ring(device.id, int(self._now()))
            except Exception as e:  # noqa: BLE001
                log.error("contacts: ring bookkeeping failed: %s", e.__class__.__name__)
        return res
