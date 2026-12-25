"""MMS test world: alice with a paired phone that advertises mms_send, plus raw-body helpers (uploads, signed part PUTs)."""
import hashlib
import json
import os
from urllib.parse import quote

import pytest

from contacts.conftest import World

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01" + bytes(range(256)) * 8          # 2061 bytes, sniffs as JPEG
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
GIF = b"GIF89a" + b"\x01\x00" * 50
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 500
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic" + b"\x00" * 100
VCARD = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ann Lee\r\nEND:VCARD\r\n"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PEER = "+61412345678"
LIMIT = 600_000


def sha(b):
    return hashlib.sha256(b).hexdigest()


class MmsWorld(World):
    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, **kw)
        self.enable(self.dev)

    def enable(self, dev, send=True, limit=LIMIT):
        caps = ["mms_recv", "mms_send"] if send else ["mms_recv"]
        r = dev.post("/api/v1/device/heartbeat", {"caps": caps, "sims": [
            {"subscription_id": 1, "number": "+61400000009", "label": "Main", "mms_max_bytes": limit}]})
        assert r.status_code == 200, r.json

    def upload(self, data=JPEG, ctype="image/jpeg", name="photo.jpg", client=None, headers=None, thumb_of=None):
        h = dict(headers if headers is not None else self.csrf)
        h["Content-Type"] = ctype
        if name is not None:
            h["X-Filename"] = quote(name)
        url = "/api/v1/attachments" + (f"?thumb_of={thumb_of}" if thumb_of else "")
        return (client or self.client).post(url, data=data, headers=h)

    def staged(self, data=JPEG, ctype="image/jpeg", name="photo.jpg"):
        r = self.upload(data, ctype, name)
        assert r.status_code == 201, r.get_data(as_text=True)
        return r.json["id"]

    def send(self, ids, to=PEER, text="look", client=None, headers=None, **kw):
        body = {"to": to, "text": text, "attachments": ids, **kw}
        return (client or self.client).post("/api/v1/messages", headers=headers if headers is not None else self.csrf,
                                            json=body)

    def pull(self, dev=None):
        return (dev or self.dev).post("/api/v1/device/jobs/pull", {})

    def dget(self, path, dev=None):
        return (dev or self.dev).get(path)

    def dput(self, path, data, dev=None, ctype="application/octet-stream"):
        d = dev or self.dev
        h = d.headers("PUT", path, data)
        h["Content-Type"] = ctype
        return d.c.put(path, data=data, headers=h)

    def inbound(self, items, dev=None):
        return (dev or self.dev).post("/api/v1/device/messages", {"messages": items})


def mms_item(dmid="m1", direction="in", address=PEER, body="hi there", parts=None, ts=1_700_000_000_000, **kw):
    it = {"device_msg_id": dmid, "direction": direction, "address": address, "body": body, "sim_subscription_id": 1,
          "ts_ms": ts, "kind": "mms",
          "parts": parts if parts is not None else [
              {"ordinal": 0, "content_type": "image/jpeg", "size": len(JPEG), "name": "IMG_1.jpg", "role": "content"}]}
    it.update(kw)
    return it


@pytest.fixture
def mw(tmp_path):
    return MmsWorld(tmp_path)


@pytest.fixture
def small(tmp_path):
    """Tiny limits so caps and quotas are cheap to hit."""
    return MmsWorld(tmp_path, settings={"mms_max_attachment_bytes": 4096, "mms_max_part_bytes": 4096,
                                        "mms_quota_bytes": 6000, "mms_max_message_bytes": 8192,
                                        "mms_max_attachments": 3})
