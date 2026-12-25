"""Task 66 (M1): the doorbell IV is HMAC(push_key, push_id)[:12], so one (push_key, push_id) must never seal two different
plaintexts (AES-GCM nonce reuse). The send doorbell's retries reuse push_id = job id; every other type rings with a fresh
random id."""
import base64
import hashlib
import hmac
import random
import re
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from smsgw.crypto.doorbell import DOORBELL_TYPES, open_doorbell
from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.db.repos import Device
from smsgw.doorbell import DoorbellService, derive_challenge_key
from smsgw.events import NullEventSink
from smsgw.fcm import FcmResult

from .test_fcm_doorbell import MASTER, PUSH_KEY, settings

SMSGW = Path(__file__).resolve().parents[2] / "smsgw"


class RecClient:
    def __init__(self):
        self.sent = []

    def send(self, token, data):
        self.sent.append(dict(data))
        return FcmResult("retry", "test")       # an undelivered ring: exactly when the server retries


def _svc(repos, client):
    class P:
        def get(self):
            return client
    return DoorbellService(repos, EnvelopeCrypto(MASTER), P(), settings(), NullEventSink(), now=lambda: 100)


@pytest.fixture
def dev(repos):
    acct = repos.accounts.create("alice", status="active")
    return repos.devices.create(Device(id="dev1", account_id=acct.id, name="p", fcm_token="FT",
                                       push_key_enc=EnvelopeCrypto(MASTER).encrypt(PUSH_KEY, b"dev1")))


@pytest.mark.parametrize("type", DOORBELL_TYPES)
def test_rings_for_the_same_push_id_are_byte_identical(repos, dev, type):
    c = RecClient()
    bell = _svc(repos, c)
    for _ in range(5):                                   # DOORBELL_MAX_ATTEMPTS rings of one job
        bell.ring(dev, type, "a" * 32)
    assert len(c.sent) == 5 and all(d == c.sent[0] for d in c.sent)


def test_challenge_key_format_unchanged_and_bound_to_key_and_id(repos, dev):
    c = RecClient()
    _svc(repos, c).ring(dev, "send", "job-1")
    p = open_doorbell(PUSH_KEY, c.sent[0])
    assert len(base64.b64decode(p["challenge_key"], validate=True)) == 16       # same format as the random value it replaces
    assert p["challenge_key"] == derive_challenge_key(PUSH_KEY, "job-1")
    assert derive_challenge_key(PUSH_KEY, "job-2") != p["challenge_key"]
    assert derive_challenge_key(b"q" * 32, "job-1") != p["challenge_key"]
    # domain-separated: not the IV material (HMAC over the bare push_id)
    iv_mac = hmac.new(PUSH_KEY, b"job-1", hashlib.sha256).digest()
    assert base64.b64decode(p["challenge_key"]) != iv_mac[:16]


def test_property_no_iv_is_ever_used_for_two_plaintexts(repos, dev):
    """Randomised rings (seeded): ids drawn from a small pool so they repeat, every type, many rings. Under one push_key,
    every IV seen must always carry the same plaintext."""
    rnd = random.Random(66)
    c = RecClient()
    bell = _svc(repos, c)
    pool = [f"{rnd.getrandbits(128):032x}" for _ in range(8)]
    owner = {pid: rnd.choice(DOORBELL_TYPES) for pid in pool}   # a push_id belongs to one ring type (callers: see below)
    used = set()
    for _ in range(300):
        pid = rnd.choice(pool)
        used.add(pid)
        bell.ring(dev, owner[pid], pid)
    by_iv: dict[str, bytes] = {}
    for d in c.sent:
        iv = base64.b64decode(d["i"])
        plain = AESGCM(PUSH_KEY).decrypt(iv, base64.b64decode(d["p"]), None)
        assert by_iv.setdefault(d["i"], plain) == plain
    assert len(by_iv) == len(used)          # one IV per push_id, and each IV only ever with one plaintext


def test_every_ring_call_site_reuses_an_id_only_for_send():
    """Audit: a push_id may be reused only by the send doorbell (the job id, whose retries must be identical); every other
    call site rings with a fresh uuid4 id, so its plaintext can never meet a second one under the same IV."""
    sites = []
    for f in sorted(SMSGW.rglob("*.py")):
        for m in re.finditer(r"_bell\.ring\(([^\n]*)\)", f.read_text()):
            sites.append((f.name, m.group(1)))
    assert sites, "no doorbell call sites found"
    for name, args in sites:
        if '"send"' in args:
            assert args.endswith("push_id=job.id"), (name, args)
        else:
            assert re.search(r'f"[a-z-]+-\{uuid\.uuid4\(\)\.hex\}"', args), (name, args)
