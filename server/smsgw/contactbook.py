"""Two-way contacts (Task 58): the merged contact book, web-side adds/edits/deletes and the change queue for phones.

A web write never touches the phone directly. It stores a *change* (add | update | delete) for the target device, rings the
phone (doorbell ``contacts_apply``) and shows the result at once as an optimistic overlay on the synced snapshot. The phone
fetches its pending changes (``GET /api/v1/device/contacts/changes``), applies them to its address book and reports each one
(``POST .../changes/result``). The phone's next completed snapshot is the truth: applied changes are then dropped.

PRIVACY: same as contacts.py. Names, numbers and notes are encrypted at rest (aad = row id), numbers carry the per-account
blind index, nothing here logs a name, number or lookup key, and audit entries carry counts only.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import uuid
from typing import Callable, Optional

from .contacts import (MAX_LABEL, MAX_NAME, MAX_NUMBER, MAX_NUMBERS, MAX_SOURCE_ID, ContactError, PlainContact,
                       fold, has_control, match_score, query_digits)
from .db.repos import ContactChange, WebContact
from .phone import normalise_number

log = logging.getLogger(__name__)

MAX_WEB_CONTACTS = 5000          # web-side contacts per account
MAX_NOTES = 2000
EXPIRE_S = 30 * 86400            # a change the phone never answered
OFFER_DEFAULT, OFFER_MAX = 100, 100
RESULTS_MAX = 100
WRITES_PER_HOUR = 300            # per account
RING_PER_HOUR = 60               # contacts_apply doorbells per device
SEARCH_MAX = 50
USABLE = ("active", "unreachable")           # devices a contact can be written to
_REASON = re.compile(r"^[a-z0-9_]{1,64}$")


def _ctl_ok(s: str, multiline: bool = False) -> bool:
    import unicodedata
    return not any(unicodedata.category(ch) in ("Cc", "Cs") and not (multiline and ch in "\n\t") for ch in s)


class ContactBook:
    def __init__(self, repos, crypto, settings, bell, audit, now: Callable[[], float], contacts, *, limiter=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._bell, self._audit, self._now = bell, audit, now
        self._cs = contacts              # ContactService (snapshot decryption)
        self._limiter = limiter

    # ------------------------------------------------------------ validation
    def clean(self, body) -> tuple[str, list[dict], str]:
        if not isinstance(body, dict):
            raise ContactError(400, "bad_request", "JSON object body required")
        name, nums, notes = body.get("name"), body.get("numbers"), body.get("notes", "")
        if notes is None:
            notes = ""
        if not isinstance(name, str) or not _ctl_ok(name):
            raise ContactError(422, "bad_name")
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME:
            raise ContactError(422, "bad_name", f"1 to {MAX_NAME} characters")
        if not isinstance(notes, str) or len(notes) > MAX_NOTES or not _ctl_ok(notes, True):
            raise ContactError(422, "bad_notes", f"max {MAX_NOTES} characters")
        if not isinstance(nums, list) or not nums:
            raise ContactError(422, "bad_numbers", "at least one number")
        if len(nums) > MAX_NUMBERS:
            raise ContactError(422, "too_many_numbers", f"max {MAX_NUMBERS}")
        out, seen = [], set()
        for i, n in enumerate(nums):
            raw = n if isinstance(n, str) else (n.get("number") if isinstance(n, dict) else None)
            if not isinstance(n, (str, dict)):
                raise ContactError(422, "bad_number", f"numbers[{i}]")
            label = "" if isinstance(n, str) else n.get("label", "")
            if (not isinstance(raw, str) or not 1 <= len(raw.strip()) <= MAX_NUMBER or not _ctl_ok(raw)
                    or not isinstance(label, str) or len(label) > MAX_LABEL or not _ctl_ok(label)):
                raise ContactError(422, "bad_number", f"numbers[{i}]")
            try:
                canon = normalise_number(raw.strip(), self._settings.default_region)
            except ValueError:
                raise ContactError(422, "invalid_number", f"numbers[{i}]") from None
            if canon in seen:
                continue
            seen.add(canon)
            out.append({"number": canon, "label": label.strip()})
        return name, out, notes.strip()

    # ------------------------------------------------------------ crypto helpers
    def _enc(self, rid: str, text: Optional[str]) -> Optional[bytes]:
        return None if text is None else self._crypto.encrypt(text.encode(), rid.encode())

    def _dec(self, rid: str, blob: Optional[bytes]) -> str:
        return "" if blob is None else self._crypto.decrypt(blob, rid.encode()).decode()

    def _payload(self, cid: str, name: str, nums: list[dict], notes: str) -> bytes:
        return self._crypto.encrypt(json.dumps({"name": name, "numbers": nums, "notes": notes},
                                               separators=(",", ":")).encode(), cid.encode())

    def _unpayload(self, c: ContactChange) -> dict:
        return json.loads(self._crypto.decrypt(c.payload_enc, c.id.encode()).decode()) if c.payload_enc else {}

    def _web_plain(self, wc: WebContact) -> tuple[str, list[dict], str]:
        return (self._dec(wc.id, wc.name_enc), json.loads(self._dec(wc.id, wc.numbers_enc)),
                self._dec(wc.id, wc.notes_enc))

    # ------------------------------------------------------------ expiry / keys
    def _expire(self) -> None:
        now = int(self._now())
        self._r.contact_book.expire(now - EXPIRE_S, now)

    @staticmethod
    def _entity(c: ContactChange):
        return ("w", c.web_contact_id) if c.web_contact_id else (c.device_id, c.contact_key)

    # ------------------------------------------------------------ the merged view
    @staticmethod
    def _sync_of(ch: Optional[ContactChange]) -> tuple[str, Optional[str]]:
        if ch is None:
            return "on_phone", None
        if ch.state == "pending":
            return "pending", None
        if ch.state == "applied":
            return "on_phone", None
        return "failed", ch.reason or "failed"

    def view(self, account_id: str, *, device_id: Optional[str] = None, include_invalid: bool = False) -> list[dict]:
        """Every contact of the account (phone snapshots + web-side), overlay applied, unsorted."""
        self._expire()
        book = self._r.contact_book
        latest: dict = {}
        for c in book.changes_for_account(account_id):          # by seq: the last one wins
            latest[self._entity(c)] = c
        webs = {wc.id: wc for wc in book.list_web(account_id) if device_id is None or wc.device_id == device_id}
        web_keys = {(wc.device_id, wc.phone_key) for wc in webs.values() if wc.phone_key and wc.device_id}
        out: list[dict] = []
        after = None
        while True:
            rows = self._r.contacts.list_page(account_id, device_id=device_id, after=after, limit=1000)
            if not rows:
                break
            after = rows[-1].id
            for row in rows:
                if (row.device_id, row.source_id) in web_keys:
                    continue                                    # a web record stands in for it until it is quiescent
                try:
                    pc = self._cs.plain(row)
                except Exception as e:  # noqa: BLE001
                    log.error("contacts: unreadable row id=%s: %s", row.id, e.__class__.__name__)
                    continue
                ch = latest.get((row.device_id, row.source_id))
                name, nums, notes, edited = pc.name, list(pc.numbers), "", False
                if ch is not None and ch.op == "delete" and ch.state in ("pending", "applied"):
                    continue
                if ch is not None and ch.op == "update":
                    p = self._unpayload(ch)
                    name, notes, edited = p["name"], p.get("notes", ""), True
                    nums = [{"number": n["number"], "label": n.get("label", ""), "valid": True} for n in p["numbers"]]
                st, why = self._sync_of(ch)
                out.append(self._pub(row.id, name, nums, "phone", edited, row.device_id, notes, st, why, include_invalid))
        for wc in webs.values():
            if wc.deleted:
                continue
            try:
                name, nums, notes = self._web_plain(wc)
            except Exception as e:  # noqa: BLE001
                log.error("contacts: unreadable web row id=%s: %s", wc.id, e.__class__.__name__)
                continue
            if wc.device_id is None:
                st, why = "web_only", None
            else:
                st, why = self._sync_of(latest.get(("w", wc.id)))
            nums = [{"number": n["number"], "label": n.get("label", ""), "valid": True} for n in nums]
            out.append(self._pub(wc.id, name, nums, "web", False, wc.device_id, notes, st, why, include_invalid))
        return [o for o in out if o is not None]

    @staticmethod
    def _pub(cid, name, nums, source, edited, device_id, notes, st, why, include_invalid) -> Optional[dict]:
        sel = [n for n in nums if include_invalid or n.get("valid")]
        if not sel:
            return None
        return {"id": cid, "name": name,
                "numbers": [{"number": n["number"], "label": n.get("label", ""),
                             **({"valid": bool(n.get("valid"))} if include_invalid else {})} for n in sel],
                "source": source, "edited": edited, "device_id": device_id, "notes": notes,
                "sync_state": st, "sync_reason": why}

    @staticmethod
    def _enc_cursor(c: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps([fold(c["name"]), c["id"]]).encode()).decode().rstrip("=")

    @staticmethod
    def _dec_cursor(s: str):
        try:
            v = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode())
            if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)):
                raise ValueError
            return v[0], v[1]
        except Exception:  # noqa: BLE001
            raise ContactError(400, "bad_cursor") from None

    def list(self, account_id: str, *, device_id: Optional[str], after: Optional[str], limit: int,
             include_invalid: bool) -> tuple[list[dict], Optional[str]]:
        limit = max(1, min(limit, 1000))
        cur = self._dec_cursor(after) if after else None
        rows = sorted(self.view(account_id, device_id=device_id, include_invalid=include_invalid),
                      key=lambda c: (fold(c["name"]), c["id"]))
        if cur:
            rows = [c for c in rows if (fold(c["name"]), c["id"]) > cur]
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, (self._enc_cursor(rows[-1]) if more and rows else None)

    def search(self, account_id: str, q: str, *, device_id: Optional[str], include_invalid: bool) -> list[dict]:
        qf = fold(q)
        tokens, digs = qf.split(), query_digits(q)
        scored = []
        for c in self.view(account_id, device_id=device_id, include_invalid=include_invalid):
            pc = PlainContact(c["id"], c["device_id"] or "", c["name"], tuple(c["numbers"]))
            sc = match_score(pc, qf, tokens, digs)
            if sc is not None:
                scored.append((sc, fold(c["name"]), c["id"], c))
        scored.sort(key=lambda t: t[:3])
        return [t[3] for t in scored[:SEARCH_MAX]]

    def find(self, account_id: str, cid: str) -> Optional[dict]:
        return next((c for c in self.view(account_id) if c["id"] == cid), None)

    # ------------------------------------------------------------ duplicates
    def duplicates(self, account_id: str, nums: list[dict], own_ids: set[str]) -> list[dict]:
        """Other contacts that already have one of these numbers (blind-index match; nothing is decrypted)."""
        blinds = {self._crypto.blind_index(account_id, n["number"]): n["number"] for n in nums}
        hits: dict[str, set[str]] = {}

        def check(cid, raw):
            if cid in own_ids:
                return
            try:
                for b in json.loads(raw):
                    if b in blinds:
                        hits.setdefault(blinds[b], set()).add(cid)
            except ValueError:
                pass
        after = None
        while True:
            rows = self._r.contacts.list_page(account_id, after=after, limit=1000)
            if not rows:
                break
            after = rows[-1].id
            for c in rows:
                check(c.id, c.number_blinds)
        for wc in self._r.contact_book.list_web(account_id):
            if not wc.deleted:
                check(wc.id, wc.number_blinds)
        return [{"code": "duplicate_number", "number": n, "contact_ids": sorted(ids)} for n, ids in hits.items()]

    # ------------------------------------------------------------ devices
    def _usable_device(self, account_id: str, device_id: str):
        d = self._r.devices.get(device_id)
        if d is None or d.account_id != account_id or d.status not in USABLE:
            return None
        return d

    def target_device(self, account_id: str, body: dict):
        """None = web only. Absent ``device_id`` = the account's default device (when usable)."""
        if "device_id" in body:
            did = body["device_id"]
            if did in (None, ""):
                return None
            if not isinstance(did, str):
                raise ContactError(422, "bad_device")
            d = self._usable_device(account_id, did)
            if d is None:
                raise ContactError(422, "device_not_available", "unknown or not connected device")
            return d
        acct = self._r.accounts.get(account_id)
        return self._usable_device(account_id, acct.default_device_id) if acct and acct.default_device_id else None

    # ------------------------------------------------------------ changes
    def _new_change(self, account_id, device_id, web_id, key, op, payload_enc_fn) -> ContactChange:
        now = int(self._now())
        cid = uuid.uuid4().hex
        ch = ContactChange(id=cid, account_id=account_id, device_id=device_id, web_contact_id=web_id, contact_key=key,
                           op=op, payload_enc=payload_enc_fn(cid) if payload_enc_fn else None, state="pending",
                           reason=None, seq=0, offered_ts=None, created_ts=now, updated_ts=now)
        return self._r.contact_book.add_change(ch)

    def _queue(self, account_id, device_id, web_id, key, op, name=None, nums=None, notes="") -> None:
        """Queue (or coalesce) a change. ``web_id`` set = a web record; ``key`` = the phone's lookup key (or None)."""
        book = self._r.contact_book
        ent = ("w", web_id) if web_id else (device_id, key)
        mine = [c for c in book.changes_for_account(account_id) if self._entity(c) == ent]
        last = mine[-1] if mine else None
        enc = (lambda cid: self._payload(cid, name, nums, notes)) if op != "delete" else None
        if op == "update" and web_id and not key and (last is None or last.state in ("failed", "rejected")):
            op = "add"                            # the phone never got this contact: send it as a (new) add
        if (op in ("add", "update") and last is not None and last.state == "pending" and last.offered_ts is None
                and last.op in ("add", "update")):
            book.update_change(last.id, payload_enc=self._payload(last.id, name, nums, notes),
                               updated_ts=int(self._now()))
            return
        if op == "delete" and last is not None and last.state == "pending" and last.offered_ts is None \
                and last.op == "update":
            book.delete_changes([last.id])
            mine = mine[:-1]
        stale = [c.id for c in mine if c.state in ("failed", "rejected")]
        if stale:
            book.delete_changes(stale)
        op_key = web_id if (web_id and not key and op != "add") else key   # gated until the add resolves, then rewritten
        self._new_change(account_id, device_id, web_id, op_key, op, enc)

    def _ring(self, device) -> None:
        if self._limiter is not None and not self._limiter.allow(f"contacts:apply-ring:dev:{device.id}",
                                                                 RING_PER_HOUR, 3600):
            return
        try:
            self._bell.ring(device, "contacts_apply", f"contacts-apply-{uuid.uuid4().hex}")
        except Exception as e:  # noqa: BLE001
            log.warning("contacts: apply ring failed device=%s: %s", device.id, e.__class__.__name__)

    # ------------------------------------------------------------ writes
    def create(self, account_id: str, body: dict) -> tuple[dict, list[dict]]:
        name, nums, notes = self.clean(body)
        dev = self.target_device(account_id, body)
        book = self._r.contact_book
        if book.count_web(account_id) >= MAX_WEB_CONTACTS:
            raise ContactError(422, "contact_limit_exceeded", f"max {MAX_WEB_CONTACTS} web contacts")
        wid, now = uuid.uuid4().hex, int(self._now())
        book.add_web(WebContact(
            id=wid, account_id=account_id, device_id=dev.id if dev else None, phone_key=None,
            name_enc=self._enc(wid, name), numbers_enc=self._enc(wid, json.dumps(nums, separators=(",", ":"))),
            notes_enc=self._enc(wid, notes) if notes else None,
            number_blinds=json.dumps([self._crypto.blind_index(account_id, n["number"]) for n in nums]),
            deleted=False, created_ts=now, updated_ts=now))
        warnings = self.duplicates(account_id, nums, {wid})
        self._audit.record(account_id, "contacts.create", "contact", wid,
                           f"numbers={len(nums)} device={'yes' if dev else 'no'}")
        if dev:
            self._queue(account_id, dev.id, wid, None, "add", name, nums, notes)
            self._ring(dev)
        return self.find(account_id, wid), warnings

    def update(self, account_id: str, cid: str, body: dict) -> tuple[dict, list[dict]]:
        name, nums, notes = self.clean(body)
        book = self._r.contact_book
        target = self._resolve(account_id, cid)
        if target is None:
            raise ContactError(404, "not_found")
        kind, obj = target
        now = int(self._now())
        if kind == "web":
            wc: WebContact = obj
            book.update_web(WebContact(
                id=wc.id, account_id=account_id, device_id=wc.device_id, phone_key=wc.phone_key,
                name_enc=self._enc(wc.id, name), numbers_enc=self._enc(wc.id, json.dumps(nums, separators=(",", ":"))),
                notes_enc=self._enc(wc.id, notes) if notes else None,
                number_blinds=json.dumps([self._crypto.blind_index(account_id, n["number"]) for n in nums]),
                deleted=False, created_ts=wc.created_ts, updated_ts=now))
            dev = self._usable_device(account_id, wc.device_id) if wc.device_id else None
            if wc.device_id:
                self._queue(account_id, wc.device_id, wc.id, wc.phone_key, "update", name, nums, notes)
            own = {wc.id}
            sid = wc.id
        else:
            row = obj
            dev = self._usable_device(account_id, row.device_id)
            self._queue(account_id, row.device_id, None, row.source_id, "update", name, nums, notes)
            own, sid = {row.id}, row.id
        self._audit.record(account_id, "contacts.update", "contact", sid,
                           f"numbers={len(nums)} device={'yes' if dev else 'no'}")
        if dev:
            self._ring(dev)
        return self.find(account_id, sid), self.duplicates(account_id, nums, own)

    def _resolve(self, account_id: str, cid: str):
        """('web', WebContact) | ('phone', Contact) | None. A phone row whose lookup key is shadowed by a web record
        resolves to that record."""
        book = self._r.contact_book
        wc = book.get_web(account_id, cid)
        if wc is not None:
            return None if wc.deleted else ("web", wc)
        row = self._r.contacts.get_for_account(account_id, cid)
        if row is None:
            return None
        for w in book.list_web(account_id):
            if w.device_id == row.device_id and w.phone_key == row.source_id and not w.deleted:
                return "web", w
        return "phone", row

    def delete(self, account_id: str, cid: str) -> dict:
        target = self._resolve(account_id, cid)
        if target is None:
            raise ContactError(404, "not_found")
        kind, obj = target
        book = self._r.contact_book
        on_phone = False
        dev = None
        if kind == "phone":
            dev = self._usable_device(account_id, obj.device_id)
            self._queue(account_id, obj.device_id, None, obj.source_id, "delete")
            on_phone = True
        else:
            wc: WebContact = obj
            dev = self._usable_device(account_id, wc.device_id) if wc.device_id else None
            changes = [c for c in book.changes_for_account(account_id) if c.web_contact_id == wc.id]
            last = changes[-1] if changes else None
            if wc.device_id is None:
                book.delete_web(wc.id)
            elif wc.phone_key:                      # it exists on the phone: delete it there (keyed by the lookup key)
                book.delete_web(wc.id)
                self._queue(account_id, wc.device_id, None, wc.phone_key, "delete")
                on_phone = True
            elif last is None or last.state in ("failed", "rejected") or (
                    last.op == "add" and last.state == "pending" and last.offered_ts is None):
                book.delete_web(wc.id)              # the phone never saw it
            else:                                   # an add is in flight: delete once it resolved
                book.update_web(WebContact(**{**wc.__dict__, "deleted": True, "updated_ts": int(self._now())}))
                self._queue(account_id, wc.device_id, wc.id, None, "delete")
                on_phone = True
        self._audit.record(account_id, "contacts.delete", "contact", cid, f"on_phone={'yes' if on_phone else 'no'}")
        if on_phone and dev:
            self._ring(dev)
        return {"ok": True, "id": cid, "also_on_phone": on_phone}

    # ------------------------------------------------------------ forget / purge
    def forget_device(self, device_id: str) -> None:
        self._r.contact_book.purge_device(device_id)

    def forget_all(self, account_id: str) -> None:
        self._r.contact_book.purge_account_synced(account_id)

    def on_snapshot(self, device) -> None:
        """A completed snapshot from ``device``: the phone is truth, so what it already applied is dropped."""
        st = next((s for s in self._r.contacts.sync_states(device.account_id, device.id) if s.device_id == device.id),
                  None)
        if st is not None:
            self._r.contact_book.reconcile(device.id, st.started_ts)

    def has_pending(self, device_id: str) -> bool:
        self._expire()
        return self._r.contact_book.has_pending(device_id)

    # ------------------------------------------------------------ device protocol
    def offer(self, device, cursor: int, limit: int) -> dict:
        self._expire()
        limit = max(1, min(limit, OFFER_MAX))
        book = self._r.contact_book
        pend = book.pending_for_device(device.id, 0)
        seen: set = set()
        ok: list[ContactChange] = []
        for c in pend:                                        # by seq; the first pending change of an entity gates the rest
            ent = self._entity(c)
            first = ent not in seen
            seen.add(ent)
            if not first or c.seq <= cursor:
                continue
            if c.op != "add" and (c.contact_key is None or (c.web_contact_id and c.contact_key == c.web_contact_id)):
                continue                                       # needs the phone's key (the add is not applied yet)
            ok.append(c)
        more = len(ok) > limit
        ok = ok[:limit]
        now = int(self._now())
        out = []
        for c in ok:
            p = self._unpayload(c)
            item = {"id": c.id, "seq": c.seq, "op": c.op, "key": None if c.op == "add" else c.contact_key,
                    "client_id": c.web_contact_id if c.op == "add" else None, "created_ts": c.created_ts}
            if c.op != "delete":
                item.update(name=p["name"], numbers=p["numbers"], notes=p.get("notes", ""))
            out.append(item)
            book.update_change(c.id, offered_ts=now)
        return {"changes": out, "next_cursor": str(ok[-1].seq) if more and ok else None, "server_time": now}

    def _closed_as(self, device, cid, state, unknown: list) -> bool:
        """A racing result post closed the change first: the same answer is an idempotent repeat (True), a different
        one is ignored and listed as unknown (False), as for a change that was already closed."""
        cur = self._r.contact_book.get_change(device.id, cid)
        if cur is None or cur.state != state:
            unknown.append(cid)
            return False
        return True

    def record(self, device, results) -> dict:
        if not isinstance(results, list) or not results or len(results) > RESULTS_MAX:
            raise ContactError(422, "bad_results", f"1 to {RESULTS_MAX} results")
        parsed = []
        for i, r in enumerate(results):
            if not isinstance(r, dict) or not isinstance(r.get("id"), str):
                raise ContactError(422, "bad_result", f"results[{i}]")
            state, reason, nk = r.get("state"), r.get("reason"), r.get("new_lookup_key")
            if state not in ("applied", "failed", "rejected"):
                raise ContactError(422, "bad_state", f"results[{i}]")
            if reason is not None and not (isinstance(reason, str) and _REASON.match(reason)):
                raise ContactError(422, "bad_reason", f"results[{i}]")
            if nk is not None and not (isinstance(nk, str) and 1 <= len(nk) <= MAX_SOURCE_ID and not has_control(nk)):
                raise ContactError(422, "bad_lookup_key", f"results[{i}]")
            parsed.append((r["id"], state, reason, nk))
        book, now = self._r.contact_book, int(self._now())
        unknown, counts = [], {"applied": 0, "failed": 0, "rejected": 0}
        for cid, state, reason, nk in parsed:
            c = book.get_change(device.id, cid)
            if c is None:
                unknown.append(cid)
                continue
            if c.state != "pending":
                if c.state != state:
                    unknown.append(cid)                      # a different answer to a closed change is ignored
                continue                                     # same answer again: idempotent
            if state == "applied":
                if c.op == "add" and nk is None:
                    raise ContactError(422, "new_lookup_key_required", cid)
                if not book.close_change_if_pending(c.id, state="applied", applied_ts=now, updated_ts=now, reason=None):
                    self._closed_as(device, cid, state, unknown)
                    continue
                if c.op == "add" and c.web_contact_id:
                    book.set_web_key(c.web_contact_id, nk)
                elif c.op == "delete" and c.web_contact_id:
                    book.delete_web(c.web_contact_id)
            else:
                if not book.close_change_if_pending(c.id, state=state, reason=reason or "failed", updated_ts=now):
                    self._closed_as(device, cid, state, unknown)
                    continue
                if c.op == "add" and c.web_contact_id:
                    for d in book.changes_for_account(c.account_id):
                        if d.web_contact_id == c.web_contact_id and d.state == "pending" and d.id != c.id:
                            book.update_change(d.id, state="failed", reason=reason or "failed", updated_ts=now)
                    wc = book.get_web(c.account_id, c.web_contact_id)
                    if wc is not None and wc.deleted:
                        book.delete_web(wc.id)
                elif c.op == "delete" and c.web_contact_id:
                    wc = book.get_web(c.account_id, c.web_contact_id)
                    if wc is not None and wc.deleted:
                        book.update_web(WebContact(**{**wc.__dict__, "deleted": False}))
            counts[state] += 1
        if any(counts.values()):
            self._audit.record(device.account_id, "contacts.apply", "device", device.id,
                               f"applied={counts['applied']} failed={counts['failed']} rejected={counts['rejected']}")
        return {"ok": True, "recorded": sum(counts.values()), "unknown": unknown}
