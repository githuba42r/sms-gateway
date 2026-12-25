"""Review H1 (final-review-phoneauth.md, Task 74a): a start supersedes the pending requests of the same identifier, phantom or
real, never by account, so two starts and one poll answer the same for every case and cannot link an email to a number."""
import pytest

from smsgw.phoneauth import REQUEST_TTL_S

from .conftest import EMAIL, SIM, AllowAll, PhoneWorld
from .test_resolution import CASES, _scenario


@pytest.fixture
def w(tmp_path):
    w = PhoneWorld(tmp_path)
    w.ns.services.limiter = AllowAll()
    return w


def _probe(w, first, second):
    """The H1 attacker probe: two public starts and one poll of each request."""
    a, b = w.browser(), w.browser()
    assert a.start(first).status_code == 200 and b.start(second).status_code == 200
    return a.status().json["status"], b.status().json["status"]


def test_two_start_probe_is_identical_across_the_resolution_matrix(w):
    """Real or phantom, every identifier answers the same: the second start supersedes the first (single-flight per identifier)."""
    w._phones = []
    seen = {}
    for name in CASES:
        ident = _scenario(w, name)
        seen[name] = _probe(w, ident, ident)
    seen["alice-sim"] = _probe(w, SIM, SIM)
    seen["absent-mobile"] = _probe(w, "+61400999111", "+61400999111")
    assert set(seen.values()) == {("superseded", "pending")}, seen


def test_email_then_mobile_of_one_account_is_not_linkable(w):
    """Email then mobile number: the first request must stay pending exactly as for two unrelated (phantom) identifiers."""
    real = _probe(w, EMAIL, SIM)                                     # alice's phone reports SIM
    phantom = _probe(w, "nobody@example.com", "+61400999111")
    mixed = _probe(w, EMAIL, "+61400999111")
    assert real == phantom == mixed == ("pending", "pending")


def test_one_ringing_request_per_account_across_identifiers(w):
    """Ringing stays single-flight per account: the older (email) request is quietly retired on the phones (auth_resolved,
    no longer listed, its decision refused) while the browser keeps seeing a plain pending request that just expires."""
    a, b = w.browser(), w.browser()
    a.start(EMAIL)
    ring_a = w.phone.last_auth()
    b.start(SIM)
    ring_b = w.phone.last_auth()
    assert ring_a["rid"] == a.rid and ring_b["rid"] == b.rid
    w.wait()
    assert a.rid in {p["rid"] for p in w.phone.bells("auth_resolved")}
    dev = w.ns.repos.devices.get(w.phone.dev.device_id)
    assert [x["request_id"] for x in w.pa.pending_for_device(dev)] == [b.rid]
    assert w.phone.decide(ring_a).status_code == 409                # retired target: already_decided
    assert a.status().json["status"] == "pending"
    w.clock.t += 31
    assert a.resend().json == {"resend_in": 30}                      # answered like a phantom; nothing rings
    w.wait()
    assert [p["rid"] for p in w.phone.bells("auth")].count(a.rid) == 1
    assert w.phone.decide(ring_b).json == {"status": "approved"}
    assert b.complete().status_code == 200
    w.clock.t += REQUEST_TTL_S
    assert a.status().json["status"] == "expired"


def test_phantom_supersedes_a_real_request_of_the_same_identifier(w):
    """A phantom start for the same identifier (e.g. the account became suspended) supersedes the real one, which is then
    resolved on its phones."""
    a = w.browser()
    a.start(EMAIL)
    w.phone.last_auth()
    w.ns.repos.accounts.set_phone_auth_suspended(w.acct.id, int(w.clock.t) + 3600)
    b = w.browser()
    b.start(EMAIL)
    assert w.ns.repos.login_requests.get(b.rid).account_id is None
    assert a.status().json["status"] == "superseded"
    w.wait()
    assert a.rid in {p["rid"] for p in w.phone.bells("auth_resolved")}
