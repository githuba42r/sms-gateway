"""MMS (docs/superpowers/specs/2026-12-25-mms-design.md): attachments, MMS send jobs and received MMS.

The server never decodes media: it reads magic bytes only (``sniff``), stores envelope-encrypted blobs
(aad = b"blob|" + blob_id) and serves plaintext to the owner only. Nothing here logs a name, a type per message, a digest
or a Message-ID; sizes are logged in aggregate only.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence
from urllib.parse import quote

from .db.repos import Attachment, AttachmentGone, Device, Job, Message, Repos
from .web.sanitize import sanitize_display

log = logging.getLogger(__name__)

# ---- content types (§3.3) --------------------------------------------------------------------------------------------------
SEND_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp", "video/mp4", "video/3gpp", "audio/mpeg",
              "audio/mp4", "audio/aac", "audio/amr", "text/vcard", "text/plain")
ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg", "audio/mp3": "audio/mpeg", "audio/x-mpeg": "audio/mpeg",
           "audio/mpeg3": "audio/mpeg", "audio/x-m4a": "audio/mp4", "audio/m4a": "audio/mp4", "audio/x-aac": "audio/aac",
           "audio/aacp": "audio/aac", "audio/x-amr": "audio/amr", "video/3gp": "video/3gpp", "text/x-vcard": "text/vcard",
           "text/directory": "text/vcard"}
FAMILY = {"image/jpeg": "jpeg", "image/png": "png", "image/gif": "gif", "image/webp": "webp", "video/mp4": "isobmff",
          "video/3gpp": "isobmff", "audio/mp4": "isobmff", "audio/mpeg": "mpeg", "audio/aac": "adts", "audio/amr": "amr",
          "text/vcard": "vcard", "text/plain": "text"}
_BY_FAMILY = {"jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "mpeg": "audio/mpeg",
              "adts": "audio/aac", "amr": "audio/amr", "vcard": "text/vcard"}
HEIF_TYPES = ("image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence", "image/avif")
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis"}
INLINE_TYPES = tuple(t for t in SEND_TYPES if t.split("/")[0] in ("image", "audio", "video"))
OCTET = "application/octet-stream"
SNIFF_BYTES = 4096
THUMB_MAX_BYTES = 64 * 1024
PDU_OVERHEAD = 2048            # estimated m-send-req headers + SMIL (the phone re-checks the real PDU)
MAX_SUBJECT_CHARS = 40         # outbound (spec §3.4)
MAX_INBOUND_SUBJECT_CHARS = 200
MAX_PARTICIPANTS = 20
MAX_PARTS = 20
MAX_MMS_ID = 128
MAX_NAME_CHARS = 100           # a served/listed name
MAX_RAW_NAME = 255             # what is stored
MAX_MMS_LIMIT = 64 * 1024 * 1024
KNOWN_CAPS = ("mms_recv", "mms_send", "phone_auth")    # phone_auth: "Approve sign-ins on this phone" (phone sign-in)


def normalise_type(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    t = raw.split(";", 1)[0].strip().lower()
    return ALIASES.get(t, t)


def _is_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        txt = codecs.getincrementaldecoder("utf-8")("strict").decode(head, final=len(head) < SNIFF_BYTES)
    except UnicodeDecodeError:
        return False
    return not any(unicodedata.category(c) == "Cc" and c not in "\t\n\r\f" for c in txt)


def sniff(data: bytes) -> str:
    """The family of ``data`` from its first bytes: jpeg png gif webp isobmff heif mpeg adts amr vcard text unknown."""
    h = bytes(data[:SNIFF_BYTES])
    if h[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if h[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp"
    if len(h) >= 12 and h[4:8] == b"ftyp":
        return "heif" if h[8:12] in _HEIF_BRANDS else "isobmff"
    if h[:5] == b"#!AMR":
        return "amr"
    if h[:3] == b"ID3":
        return "mpeg"
    if len(h) >= 2 and h[0] == 0xFF:
        if (h[1] & 0xF6) == 0xF0:          # ADTS: 12-bit sync, layer 00
            return "adts"
        if (h[1] & 0xE0) == 0xE0 and (h[1] & 0x06) != 0 and (h[1] & 0x18) != 0x08:   # MPEG audio frame sync, layer != 00
            return "mpeg"
    body = h[3:] if h[:3] == b"\xef\xbb\xbf" else h
    if body.lstrip()[:11].upper() == b"BEGIN:VCARD":
        return "vcard"
    if h and _is_text(h):
        return "text"
    return "unknown"


def _agrees(ctype: str, fam: str) -> bool:
    want = FAMILY.get(ctype)
    return want == fam or (want == "text" and fam == "vcard")


def check_upload_type(declared: Any, data: bytes) -> str:
    """The stored type of a web upload, or MmsError 422 unsupported_type | type_mismatch."""
    t = normalise_type(declared)
    fam = sniff(data)
    if t in HEIF_TYPES or fam == "heif":
        raise MmsError(422, "unsupported_type", "HEIC/HEIF is not supported for MMS: convert it to JPEG first")
    if t not in SEND_TYPES:
        raise MmsError(422, "unsupported_type", "allowed: " + ", ".join(SEND_TYPES))
    if not _agrees(t, fam):
        raise MmsError(422, "type_mismatch", f"the file content is not {t}")
    return t


def inbound_type(declared: Any, data: bytes) -> str:
    """The stored type of a received part: the declared allow-listed type when the bytes agree, else the type the bytes
    clearly are, else application/octet-stream (SVG, HTML, XML and anything script-capable always end up here)."""
    t = normalise_type(declared)
    fam = sniff(data)
    if t in SEND_TYPES and _agrees(t, fam):
        return t
    if fam in _BY_FAMILY:
        return _BY_FAMILY[fam]
    if fam == "isobmff":
        return "audio/mp4" if t.startswith("audio/") else ("video/3gpp" if t == "video/3gpp" else "video/mp4")
    return OCTET


def display_type(declared: Any) -> str:
    t = normalise_type(declared)
    return t if t in SEND_TYPES else OCTET


# ---- filenames ---------------------------------------------------------------------------------------------------------------
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp", "video/mp4": "mp4",
        "video/3gpp": "3gp", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac", "audio/amr": "amr",
        "text/vcard": "vcf", "text/plain": "txt"}


def clean_name(raw: Any) -> Optional[str]:
    """A file name for display/serving: path separators and control characters removed, invisible format characters made
    visible (the shared display sanitiser), at most MAX_NAME_CHARS. None when nothing is left."""
    if not isinstance(raw, str):
        return None
    v = "".join(c for c in raw if unicodedata.category(c) != "Cc")
    v = v.replace("/", "_").replace("\\", "_").strip().lstrip(".")
    v = sanitize_display(v)[:MAX_NAME_CHARS].strip()
    return v or None


def default_name(ctype: str) -> str:
    return "attachment." + _EXT.get(ctype, "bin")


def content_disposition(ctype: str, name: Optional[str]) -> str:
    """RFC 6266: inline only for allow-listed image/audio/video types, else attachment; ASCII fallback + filename*."""
    n = clean_name(name) or default_name(ctype)
    kind = "inline" if ctype in INLINE_TYPES else "attachment"
    ascii_ = re.sub(r'[^A-Za-z0-9._ -]', "_", n)[:MAX_NAME_CHARS] or "attachment"
    return f"{kind}; filename=\"{ascii_}\"; filename*=UTF-8''{quote(n, safe='')}"


ATTACHMENT_CSP = "sandbox; default-src 'none'; img-src 'self'; media-src 'self'"


def serving_headers(ctype: str, name: Optional[str]) -> dict:
    """The exact response headers of GET /api/v1/attachments/{id} (spec §3.4); the app's after_request must not change them."""
    return {"Content-Type": ctype, "Content-Disposition": content_disposition(ctype, name),
            "Content-Security-Policy": ATTACHMENT_CSP, "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin", "Cache-Control": "private, no-store",
            "Accept-Ranges": "bytes"}


# ---- capabilities (heartbeat / register) --------------------------------------------------------------------------------------
def parse_caps(raw: Any) -> Optional[str]:
    """``caps`` from the phone -> stored JSON text (known values only, sorted), None when absent; ValueError if malformed."""
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 16 or not all(isinstance(c, str) and len(c) <= 32 for c in raw):
        raise ValueError("caps must be a list of short strings")
    return json.dumps(sorted({c for c in raw if c in KNOWN_CAPS}))


def parse_mms_limits(raw_sims: Any) -> dict[int, Optional[int]]:
    """{subscription_id: mms_max_bytes} from the sims list (already validated for shape); ValueError if a limit is bad."""
    out: dict[int, Optional[int]] = {}
    for item in raw_sims if isinstance(raw_sims, list) else ():
        if not isinstance(item, dict):
            continue
        v = item.get("mms_max_bytes")
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_MMS_LIMIT):
            raise ValueError(f"mms_max_bytes must be 1..{MAX_MMS_LIMIT} or null")
        sid = item.get("subscription_id")
        if isinstance(sid, int) and not isinstance(sid, bool):
            out[sid] = v
    return out


def device_caps(device: Device) -> set[str]:
    try:
        v = json.loads(device.caps) if device.caps else []
    except ValueError:
        return set()
    return {c for c in v if isinstance(c, str)} if isinstance(v, list) else set()


class MmsError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


@dataclass
class SendPlan:
    """Validated attachments of one POST /api/v1/messages (shared by every recipient's job)."""
    ids: list[str]
    consume: bool                       # the staged uploads are taken over by the first job created
    sources: list[dict] = field(default_factory=list)
    total: int = 0
    limit: int = 0


class MmsService:
    def __init__(self, repos: Repos, crypto, settings, now: Callable[[], float], *, live=None):
        self._r, self._crypto, self._s, self._now, self._live = repos, crypto, settings, now, live

    # ---- helpers ----
    def _ts(self) -> int:
        return int(self._now())

    def _enc_name(self, aid: str, name: Optional[str]) -> Optional[bytes]:
        return self._crypto.encrypt(name.encode(), f"{aid}|name".encode()) if name else None

    def _dec_name(self, a: Attachment) -> Optional[str]:
        if not a.name_enc:
            return None
        try:
            return self._crypto.decrypt(a.name_enc, f"{a.id}|name".encode()).decode()
        except Exception:  # noqa: BLE001
            return None

    def _enc_digest(self, aid: str, hexdigest: str) -> bytes:
        return self._crypto.encrypt(hexdigest.encode(), f"{aid}|digest".encode())

    def _dec_digest(self, a: Attachment) -> str:
        return self._crypto.decrypt(a.digest_enc, f"{a.id}|digest".encode()).decode()

    def _seal(self, blob_id: str, data: bytes) -> bytes:
        return self._crypto.encrypt(data, b"blob|" + blob_id.encode())

    def _open(self, a: Attachment) -> Optional[bytes]:
        ct = self._r.blobs.get(a.blob_id) if a.blob_id else None
        if ct is None:
            return None
        return self._crypto.decrypt(ct, b"blob|" + a.blob_id.encode())

    def mms_blind(self, account_id: str, mms_message_id: str) -> str:
        return self._crypto.blind_index(account_id, "mmsid\x00" + mms_message_id)

    def enabled(self) -> bool:
        return bool(self._s.mms_enabled)

    def can_send(self, device: Device) -> bool:
        return self.enabled() and "mms_send" in device_caps(device)

    def sim_limit(self, device: Device, sim_id: Optional[int]) -> int:
        for s in self._r.devices.list_sims(device.id):
            if s.subscription_id == sim_id and s.mms_max_bytes:
                return int(s.mms_max_bytes)
        return int(self._s.mms_send_fallback_limit)

    # ---- web uploads (POST/DELETE /api/v1/attachments) ----
    def stage(self, account_id: str, declared: Any, raw_name: Optional[str], data: bytes,
              thumb_of: Optional[str] = None) -> dict:
        if not self.enabled():
            raise MmsError(403, "mms_disabled")
        if not data:
            raise MmsError(422, "empty")
        if len(data) > self._s.mms_max_attachment_bytes:
            raise MmsError(413, "payload_too_large", f"max {self._s.mms_max_attachment_bytes} bytes")
        role = "content"
        if thumb_of is not None:
            parent = self._r.attachments.get(thumb_of)
            if (parent is None or parent.account_id != account_id or parent.state != "staged" or parent.role != "content"
                    or parent.job_id or parent.message_id):
                raise MmsError(422, "unknown_attachment", "thumb_of must be a staged upload of yours")
            if len(data) > THUMB_MAX_BYTES:
                raise MmsError(413, "payload_too_large", f"a thumbnail is at most {THUMB_MAX_BYTES} bytes")
            if normalise_type(declared) != "image/jpeg":
                raise MmsError(422, "unsupported_type", "a thumbnail is image/jpeg")
            role = "thumb"
        ctype = check_upload_type(declared, data)
        now = self._ts()
        aid, bid = uuid.uuid4().hex, uuid.uuid4().hex
        name = raw_name[:MAX_RAW_NAME] if isinstance(raw_name, str) and raw_name.strip() else None
        row = Attachment(id=aid, account_id=account_id, content_type=ctype, size=len(data), state="staged",
                         created_ts=now, role=role, thumb_of=thumb_of if role == "thumb" else None,
                         name_enc=self._enc_name(aid, name),
                         digest_enc=self._enc_digest(aid, hashlib.sha256(data).hexdigest()), blob_id=bid,
                         expires_ts=now + self._s.mms_staged_ttl_s)
        if not self._r.attachments.stage(row, self._seal(bid, data), self._s.mms_quota_bytes, now):
            raise MmsError(422, "quota_exceeded", f"attachment storage is full ({self._s.mms_quota_bytes} bytes)")
        return {"id": aid, "content_type": ctype, "size": len(data), "expires_ts": row.expires_ts}

    def delete_staged(self, account_id: str, attachment_id: str) -> None:
        res = self._r.attachments.delete_staged(account_id, attachment_id)
        if res == "not_found":
            raise MmsError(404, "not_found")
        if res == "in_use":
            raise MmsError(409, "in_use", "the attachment was already sent")

    def open_for_client(self, account_id: str, attachment_id: str, restrict_device: Optional[str],
                        thumb: bool) -> Optional[tuple[Attachment, bytes, Optional[str]]]:
        """(row, plaintext, name) for the owner, None otherwise (other account, other device for a device-bound token,
        pending/missing, no thumbnail)."""
        a = self._r.attachments.get(attachment_id)
        if a is None or a.account_id != account_id:
            return None
        if restrict_device is not None and a.device_id != restrict_device:
            return None
        if thumb:
            a = self._r.attachments.thumb_for(a.id)
            if a is None or a.account_id != account_id:
                return None
        if a.state not in ("ready", "staged"):
            return None
        data = self._open(a)
        if data is None:
            return None
        return a, data, self._dec_name(a)

    # ---- listing (messages / search / webhooks) ----
    def view(self, a: Attachment, has_thumb: bool) -> dict:
        return {"id": a.id, "content_type": a.content_type, "size": a.size, "name": clean_name(self._dec_name(a)),
                "state": a.state, "has_thumb": has_thumb}

    def _views(self, rows: Sequence[Attachment]) -> dict[str, list[dict]]:
        thumbs = {a.thumb_of for a in rows if a.role == "thumb" and a.state in ("ready", "staged")}
        out: dict[str, list[dict]] = {}
        for a in rows:
            if a.role != "content":
                continue
            out.setdefault(a.job_id or a.message_id, []).append(self.view(a, a.id in thumbs))
        return out

    def attachments_for(self, entries: Sequence[Any]) -> dict[str, list[dict]]:
        """{entry id: [attachment views]} for the MMS entries among ``entries`` (PlainMessage)."""
        mids = [e.id for e in entries if getattr(e, "kind", "sms") == "mms" and not e.job_id]
        jids = [e.job_id for e in entries if getattr(e, "kind", "sms") == "mms" and e.job_id]
        if not mids and not jids:
            return {}
        return self._views(self._r.attachments.for_entries(message_ids=mids, job_ids=jids))

    def webhook_fields(self, *, message: Optional[Message] = None, job: Optional[Job] = None) -> dict:
        """message.kind/subject/attachments for a webhook payload (metadata + a url; never content)."""
        row = message or job
        if row is None or row.kind != "mms":
            return {}
        rows = (self._r.attachments.for_message(message.id) if message is not None else self._r.attachments.for_job(job.id))
        base = self._s.public_url.rstrip("/")
        atts = []
        for v in self._views(rows).get(row.id, []):
            atts.append({k: v[k] for k in ("id", "content_type", "size", "name", "state")}
                        | {"url": f"{base}/api/v1/attachments/{v['id']}"})
        return {"kind": "mms", "subject": self.subject_of(row), "attachments": atts}

    def subject_of(self, row) -> Optional[str]:
        if not getattr(row, "subject_enc", None):
            return None
        try:
            return self._crypto.decrypt(row.subject_enc, f"{row.id}|subject".encode()).decode()
        except Exception:  # noqa: BLE001
            return None

    def participants_of(self, m: Message) -> list[str]:
        if not m.participants_enc:
            return []
        try:
            v = json.loads(self._crypto.decrypt(m.participants_enc, f"{m.id}|participants".encode()).decode())
        except Exception:  # noqa: BLE001
            return []
        return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

    # ---- MMS send jobs ----
    def plan(self, account_id: str, device: Device, sim_id: Optional[int], ids: Any, text: str,
             subject: Optional[str], existing_job_ids: Sequence[str] = ()) -> SendPlan:
        from .jobs import BadRequest, DeviceLacksMms, MmsDisabled
        if not self.enabled():
            raise MmsDisabled()
        if not isinstance(ids, list) or not all(isinstance(i, str) and 0 < len(i) <= 64 for i in ids):
            raise BadRequest("unknown_attachment", "attachments must be a list of attachment ids")
        if len(ids) > self._s.mms_max_attachments:
            raise BadRequest("too_many_attachments", f"max {self._s.mms_max_attachments}")
        if len(set(ids)) != len(ids):
            raise BadRequest("unknown_attachment", "an attachment is listed twice")
        if not self.can_send(device):
            raise DeviceLacksMms(detail="this phone cannot send MMS: turn on \"MMS sending (Beta)\" in the app")
        rows = [self._r.attachments.get(i) for i in ids]
        staged = [r is not None and r.account_id == account_id and r.role == "content" and r.state == "staged"
                  and r.job_id is None and r.message_id is None and (r.expires_ts or 0) >= self._ts() for r in rows]
        replay = [r is not None and r.account_id == account_id and r.role == "content" and r.job_id in existing_job_ids
                  for r in rows]
        if not (all(staged) or (ids and all(replay))):
            raise BadRequest("unknown_attachment", "an attachment is unknown, expired or already sent")
        plan = SendPlan(ids=list(ids), consume=all(staged))
        for i, r in enumerate(rows):
            th = self._r.attachments.thumb_for(r.id)
            plan.sources.append({"blob_id": r.blob_id, "content_type": r.content_type, "size": r.size, "ordinal": i,
                                 "name": self._dec_name(r), "digest": self._dec_digest(r),
                                 "thumb": None if th is None else {"blob_id": th.blob_id, "size": th.size,
                                                                   "content_type": th.content_type,
                                                                   "digest": self._dec_digest(th)}})
        plan.total = sum(r.size for r in rows) + len(text.encode()) + len((subject or "").encode()) + PDU_OVERHEAD
        plan.limit = self.sim_limit(device, sim_id)
        if plan.total > plan.limit:
            raise BadRequest("mms_too_large", str(plan.limit))
        return plan

    def encrypt_subject(self, job_id: str, subject: Optional[str]) -> Optional[bytes]:
        return self._crypto.encrypt(subject.encode(), f"{job_id}|subject".encode()) if subject else None

    def create_job(self, job: Job, plan: SendPlan) -> bool:
        """Writes the MMS job with its attachment rows (see AttachmentRepo.create_job). The first job of a request takes
        over the staged uploads, the others get copies sharing the blobs."""
        from .jobs import BadRequest
        now = self._ts()
        try:
            if plan.consume:
                ok = self._r.attachments.create_job(job, plan.ids, (), now)
                if ok:
                    plan.consume = False
                return ok
            return self._r.attachments.create_job(job, (), self._copies(job, plan, now), now)
        except AttachmentGone:
            raise BadRequest("unknown_attachment", "an attachment was removed or already sent") from None

    def create_jobs(self, jobs: Sequence[Job], plan: SendPlan) -> bool:
        """Task 71: every recipient's MMS job of one request in ONE transaction (all or nothing). The first job takes over
        the staged uploads (when the plan still consumes them), the others get copies sharing the blobs."""
        from .jobs import BadRequest
        now = self._ts()
        items, consume = [], plan.consume
        for job in jobs:
            if consume:
                items.append((job, plan.ids, ()))
                consume = False
            else:
                items.append((job, (), self._copies(job, plan, now)))
        try:
            ok = self._r.attachments.create_jobs(items, now)
        except AttachmentGone:
            raise BadRequest("unknown_attachment", "an attachment was removed or already sent") from None
        if ok and plan.consume and jobs:
            plan.consume = False
        return ok

    def _copies(self, job: Job, plan: SendPlan, now: int) -> list[Attachment]:
        out = []
        for src in plan.sources:
            aid = uuid.uuid4().hex
            out.append(Attachment(id=aid, account_id=job.account_id, content_type=src["content_type"], size=src["size"],
                                  state="ready", created_ts=now, job_id=job.id, device_id=job.device_id,
                                  ordinal=src["ordinal"], name_enc=self._enc_name(aid, src["name"]),
                                  digest_enc=self._enc_digest(aid, src["digest"]), blob_id=src["blob_id"]))
            th = src["thumb"]
            if th is not None:
                tid = uuid.uuid4().hex
                out.append(Attachment(id=tid, account_id=job.account_id, content_type=th["content_type"],
                                      size=th["size"], state="ready", created_ts=now, job_id=job.id,
                                      device_id=job.device_id, ordinal=src["ordinal"], role="thumb", thumb_of=aid,
                                      digest_enc=self._enc_digest(tid, th["digest"]), blob_id=th["blob_id"]))
        return out

    def manifest_attachments(self, job: Job) -> list[dict]:
        out = []
        for a in self._r.attachments.for_job(job.id):
            if a.role != "content":
                continue
            out.append({"id": a.id, "content_type": a.content_type, "size": a.size, "sha256": self._dec_digest(a),
                        "name": clean_name(self._dec_name(a))})
        return out

    def device_download(self, device: Device, job_id: str, attachment_id: str) -> bytes:
        j = self._r.jobs.get(job_id)
        if j is None or j.account_id != device.account_id:
            raise MmsError(404, "not_found")
        if j.device_id != device.id:
            raise MmsError(403, "not_leasing_device")
        if j.state != "leased" or j.lease_expires_ts is None or j.lease_expires_ts < self._ts():
            raise MmsError(410, "lease_expired")
        a = self._r.attachments.get(attachment_id)
        if a is None or a.job_id != j.id or a.role != "content" or a.state != "ready":
            raise MmsError(404, "not_found")
        data = self._open(a)
        if data is None:
            raise MmsError(404, "not_found")
        return data

    def record_mms_id(self, job: Job, mms_message_id: str) -> None:
        self._r.attachments.set_job_mms_id(job.id, self.mms_blind(job.account_id, mms_message_id))

    # ---- received MMS (POST /api/v1/device/messages items with kind "mms") ----
    def validate_item(self, i: int, it, canonical: Callable[[Any], str]) -> None:
        """Shape checks of the MMS-only fields (all-or-nothing with the batch). Raises MessageError 422."""
        from .messages import MessageError

        def bad(code):
            return MessageError(422, code, f"messages[{i}]")
        if it.subject is not None and (not isinstance(it.subject, str) or len(it.subject) > MAX_INBOUND_SUBJECT_CHARS):
            raise bad("bad_subject")
        if it.mms_message_id is not None and (not isinstance(it.mms_message_id, str)
                                              or not 0 < len(it.mms_message_id) <= MAX_MMS_ID):
            raise bad("bad_mms_message_id")
        if it.participants is not None:
            if not isinstance(it.participants, list) or len(it.participants) > MAX_PARTICIPANTS:
                raise bad("bad_participants")
            for p in it.participants:
                canonical(p)
        parts = it.parts if it.parts is not None else []
        if not isinstance(parts, list) or len(parts) > MAX_PARTS:
            raise bad("bad_parts")
        ords = set()
        for p in parts:
            if not isinstance(p, dict):
                raise bad("bad_parts")
            o, size = p.get("ordinal"), p.get("size")
            if isinstance(o, bool) or not isinstance(o, int) or not 0 <= o <= 9999 or o in ords:
                raise bad("bad_parts")
            if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= 2 ** 40:
                raise bad("bad_parts")
            if not isinstance(p.get("content_type"), str) or len(p["content_type"]) > 100:
                raise bad("bad_parts")
            if p.get("name") is not None and (not isinstance(p["name"], str) or len(p["name"]) > 1024):
                raise bad("bad_parts")
            if p.get("role", "content") not in ("content", "thumb"):
                raise bad("bad_parts")
            ords.add(o)
        for p in parts:
            if p.get("role", "content") == "thumb":
                t = p.get("thumb_of")
                if isinstance(t, bool) or not isinstance(t, int) or t not in ords or t == p["ordinal"] or \
                        next(q for q in parts if q["ordinal"] == t).get("role", "content") != "content":
                    raise bad("bad_parts")

    def _pending(self, message_id: str) -> list[int]:
        return sorted(a.ordinal for a in self._r.attachments.for_message(message_id) if a.state == "pending")

    def ingest(self, device: Device, it, addr: str, body: str, address_blind: str,
               canonical: Callable[[Any], str]) -> tuple[str, list[int], Optional[str]]:
        """One MMS item: (outcome, parts_needed, stored message id). outcome stored | duplicate | matched | deleted."""
        acct = device.account_id
        if self._r.messages.is_tombstoned(device.id, it.device_msg_id):
            return "deleted", [], None
        old = self._r.messages.get_by_device_msg(device.id, it.device_msg_id)
        if old is not None:
            return "duplicate", self._pending(old.id), None
        blind = self.mms_blind(acct, it.mms_message_id) if it.mms_message_id else None
        if it.direction == "out":
            if self._r.jobs.by_matched_upload(device.id, it.device_msg_id) is not None:
                return "matched", [], None
            if blind:
                job = self._r.attachments.job_by_mms_id(device.id, blind)
                if job is not None:                    # the phone's Sent copy of our own MMS job: the job is the entry
                    if job.matched_device_msg_id is None:
                        self._r.jobs.claim_upload(job.id, it.device_msg_id)
                    return "matched", [], None
                if self._r.attachments.mms_tombstoned(device.id, blind):
                    return "deleted", [], None
        mid, now = uuid.uuid4().hex, self._ts()
        aad = mid.encode()
        parts = list(it.parts or [])
        rows, budget, by_ord = [], 0, {}
        for p in sorted(parts, key=lambda p: p["ordinal"]):
            by_ord[p["ordinal"]] = uuid.uuid4().hex
        for p in sorted(parts, key=lambda p: p["ordinal"]):
            aid = by_ord[p["ordinal"]]
            size = int(p["size"])
            state = "pending"
            if (not self.enabled() or size > self._s.mms_max_part_bytes
                    or budget + size > self._s.mms_max_message_bytes):
                state = "missing"                      # too large (or MMS off): the text is kept, the part never requested
            else:
                budget += size
            role = p.get("role", "content")
            name = p.get("name")
            rows.append(Attachment(id=aid, account_id=acct, content_type=display_type(p.get("content_type")), size=size,
                                   state=state, created_ts=now, message_id=mid, device_id=device.id,
                                   ordinal=p["ordinal"], role=role,
                                   thumb_of=by_ord.get(p.get("thumb_of")) if role == "thumb" else None,
                                   name_enc=self._enc_name(aid, name[:MAX_RAW_NAME] if isinstance(name, str) and name.strip()
                                                           else None)))
        others = []
        for p in it.participants or []:
            c = canonical(p)
            if c != addr and c not in others:
                others.append(c)
        msg = Message(id=mid, account_id=acct, device_id=device.id, device_msg_id=it.device_msg_id,
                      direction=it.direction, address_enc=self._crypto.encrypt(addr.encode(), aad),
                      address_blind=address_blind, body_enc=self._crypto.encrypt(body.encode(), aad), ts_ms=it.ts_ms,
                      sim_subscription_id=it.sim_subscription_id, kind="mms",
                      subject_enc=(self._crypto.encrypt(it.subject.encode(), f"{mid}|subject".encode())
                                   if it.subject else None),
                      participants_enc=(self._crypto.encrypt(json.dumps(others).encode(), f"{mid}|participants".encode())
                                        if others else None),
                      mms_message_id_blind=blind, parts_pending=sum(1 for r in rows if r.state == "pending"))
        if not self._r.attachments.insert_mms_message(msg, rows):
            old = self._r.messages.get_by_device_msg(device.id, it.device_msg_id)
            return "duplicate", self._pending(old.id) if old else [], None
        return "stored", sorted(r.ordinal for r in rows if r.state == "pending"), mid

    def _part_row(self, device: Device, device_msg_id: str, ordinal: int) -> tuple[Message, Attachment]:
        m = self._r.messages.get_by_device_msg(device.id, device_msg_id)
        if m is None:
            if self._r.messages.is_tombstoned(device.id, device_msg_id):
                raise MmsError(410, "deleted", "the message was deleted from the gateway: drop it")
            raise MmsError(404, "not_found")
        a = self._r.attachments.by_ordinal(m.id, ordinal)
        if a is None:
            raise MmsError(404, "not_found")
        return m, a

    def _parts_done(self, m: Message, pending: Optional[int]) -> None:
        if pending == 0 and self._live is not None:
            try:
                self._live.publish(m.account_id, "message.updated", {"id": m.id, "reason": "parts"}, m.device_id)
            except Exception as e:  # noqa: BLE001
                log.error("mms: live update failed: %s", e.__class__.__name__)

    def put_part(self, device: Device, device_msg_id: str, ordinal: int, data: bytes) -> dict:
        if not self.enabled():
            raise MmsError(403, "mms_disabled")
        m, a = self._part_row(device, device_msg_id, ordinal)
        if a.state == "ready":
            return {"duplicate": True}
        if a.state == "missing":
            # Task 71 (L5): never requested (too large for MMS_MAX_PART_BYTES / MMS_MAX_MESSAGE_BYTES), refused for quota or
            # reported gone: final. Answered like a repeat (the phone stops uploading it); nothing is stored.
            return {"duplicate": True}
        if len(data) != a.size:
            raise MmsError(422, "size_mismatch", f"expected {a.size} bytes")
        ctype = inbound_type(a.content_type, data)
        bid = uuid.uuid4().hex
        try:
            status, pending = self._r.attachments.store_part(
                a.id, bid, m.account_id, self._seal(bid, data), ctype, self._enc_digest(a.id, hashlib.sha256(data).hexdigest()),
                self._ts(), self._s.mms_quota_bytes)
        except AttachmentGone:
            return {"duplicate": True}
        if status == "gone":
            raise MmsError(404, "not_found")
        if status in ("duplicate", "not_requested"):
            return {"duplicate": True}
        self._parts_done(m, pending)
        if status == "quota":
            log.warning("mms: part refused, account over quota device=%s", device.id)
            raise MmsError(507, "quota_exceeded", "attachment storage of this account is full")
        return {"stored": True}

    def part_missing(self, device: Device, device_msg_id: str, ordinal: int) -> dict:
        m, a = self._part_row(device, device_msg_id, ordinal)
        if a.state == "ready":
            return {"duplicate": True}
        self._parts_done(m, self._r.attachments.mark_missing(a.id))
        return {"missing": True}

    # ---- housekeeping (scheduler) ----
    def sweep(self, now: float) -> tuple[int, int]:
        staged = self._r.attachments.purge_expired_staged(int(now))
        orphans = self._r.blobs.delete_orphans()
        if staged or orphans:
            log.info("mms: purged %d expired uploads, %d orphan blobs", staged, orphans)
        return staged, orphans
