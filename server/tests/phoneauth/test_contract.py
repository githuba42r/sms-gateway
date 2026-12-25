"""Phone sign-in wire contract: replays docs/test-vectors-phone-auth.json `contract` against the real app. The same section is asserted
on the phone side by android/.../auth/AuthContractTest.kt (decision bodies byte for byte, view/pending/answer parsing) and on the
extension side by extension/tests/contract.test.js (fetch shaping and answer parsing). The random request id, poll secret, number and
state are pinned to `contract.fixed`, so every request body and answer here is the exact one the clients are tested with."""
import json
import secrets as real_secrets
from pathlib import Path

import pytest

from smsgw import phoneauth as pamod
from smsgw import totp

from .conftest import EMAIL, PhoneWorld

C = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-phone-auth.json").read_text())["contract"]
F = C["fixed"]


class PinnedSecrets:
    """The first request gets the contract's id, poll secret, number and state; later calls are random as in production."""

    def __init__(self):
        self.q16 = [F["request_id"], F["state"]]
        self.q32 = [F["poll_secret"]]
        self.num = [F["number"] - 10]

    def token_urlsafe(self, n=None):
        q = self.q16 if n == 16 else self.q32 if n == 32 else []
        return q.pop(0) if q else real_secrets.token_urlsafe(n)

    def randbelow(self, n):
        return self.num.pop(0) if self.num else real_secrets.randbelow(n)


@pytest.fixture
def cw(tmp_path, monkeypatch):
    monkeypatch.setattr(pamod, "secrets", PinnedSecrets())
    w = PhoneWorld(tmp_path)
    w.clock.t = float(C["now"])
    w.c = w.app.test_client()
    w.c.environ_base.update({"REMOTE_ADDR": F["requester_ip"], "HTTP_USER_AGENT": F["user_agent"]})
    return w


def acct_bytes(w, s: str) -> bytes:
    """A contract body with the contract account id replaced by the real one (same bytes otherwise)."""
    return s.replace(C["account_id"], w.acct.id).encode()


def with_acct(w, o):
    return json.loads(json.dumps(o).replace(C["account_id"], w.acct.id))


def call(w, req, body=None, headers=None):
    h = dict(req.get("headers", {}))
    h.update(headers or {})
    data = body if body is not None else req.get("body")
    kw = {"headers": h}
    if data is not None:
        kw["data"] = json.dumps(data)
    return w.c.open(req["path"], method=req["method"], **kw)


def at(w, off):
    w.clock.t = float(C["now"] + off)


def start(w):
    r = call(w, C["start"]["request"])
    assert r.status_code == C["start"]["response"]["status"] and r.json == C["start"]["response"]["body"], r.json
    return r


def device_post(w, body: bytes, path=None):
    path = path or C["device"]["decision"]["path"]
    return w.phone.dev.c.post(path, data=body, headers=w.phone.dev.headers("POST", path, body))


def status_is(w, name):
    want = C["status"]["responses"][name]
    if "at" in want:
        at(w, want["at"])
    r = call(w, C["status"]["request"])
    assert r.status_code == want["status"] and r.json == want["body"], (name, r.json)


def test_methods_and_start_exact(cw):
    m = C["methods"]
    r = call(cw, m["request"])
    assert r.status_code == m["response"]["status"] and r.json == m["response"]["body"]
    start(cw)
    bad = C["start"]["invalid_identifier"]
    r = call(cw, C["start"]["request"], body=bad["body"])
    assert r.status_code == bad["response"]["status"] and r.json == bad["response"]["body"]


def test_ring_view_pending_and_the_approve_body_the_phone_builds(cw):
    start(cw)
    status_is(cw, "pending")
    ring = cw.phone.last_auth()
    v = with_acct(cw, C["device"]["view"]["response"]["body"])
    # the push carries the same fields as the view (the phone may use either)
    assert {k: ring[k] for k in ("rid", "ts", "n", "st", "exp", "m")} == {
        "rid": v["request_id"], "ts": v["ts"], "n": v["n"], "st": v["st"], "exp": v["exp"], "m": v["m"]}
    assert ring["aid"] == v["account_id"] and ring["server_url"] == v["server"]
    assert ring["push_id"].startswith("auth-")
    r = cw.phone.dev.get(C["device"]["view"]["request"]["path"])
    assert r.status_code == 200 and r.json == v, r.json
    r = cw.phone.dev.get(C["device"]["pending"]["request"]["path"])
    assert r.status_code == 200 and r.json == with_acct(cw, C["device"]["pending"]["response"]["body"]), r.json
    d = C["device"]["decision"]["approve"]
    at(cw, d["at"])
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == d["response"]["status"] and r.json == d["response"]["body"], r.json
    rp = C["device"]["decision"]["replay"]
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == rp["status"] and r.json == rp["body"]
    dec = C["device"]["view"]["decided"]
    r = cw.phone.dev.get(C["device"]["view"]["request"]["path"])
    assert r.status_code == dec["status"] and r.json["status"] == dec["status_value"] and r.json["st"] is dec["st"]
    assert cw.phone.dev.get(C["device"]["pending"]["request"]["path"]).json == {"requests": []}
    status_is(cw, "approved")
    # extension complete: an API token with the contract's label and scopes
    k = C["complete"]
    r = call(cw, k["request"], body=k["bodies"]["first"])
    t = k["token"]
    assert r.status_code == t["status"] and sorted(r.json) == t["keys"], r.json
    assert r.json["scopes"] == t["scopes"] and r.json["label"] == t["label"] and r.json["token"].startswith(t["token_prefix"])
    status_is(cw, "completed")
    r = call(cw, k["request"], body={})
    assert r.status_code == k["not_approved"]["status"] and r.json == k["not_approved"]["body"]


@pytest.mark.parametrize("name", ["wrong_number", "deny_declined", "deny_not_me"])
def test_refusal_bodies(cw, name):
    start(cw)
    cw.phone.last_auth()
    d = C["device"]["decision"][name]
    at(cw, d["at"])
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == d["response"]["status"] and r.json == d["response"]["body"], r.json
    status_is(cw, "denied")
    want = {"wrong_number": "wrong_number", "deny_declined": "declined", "deny_not_me": "not_me"}[name]
    assert cw.ns.repos.login_requests.get(F["request_id"]).reason == want


@pytest.mark.parametrize("name", ["bad_state", "malformed"])
def test_rejected_decisions(cw, name):
    start(cw)
    cw.phone.last_auth()
    d = C["device"]["decision"][name]
    at(cw, d["at"])
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == d["response"]["status"] and r.json == d["response"]["body"], r.json
    assert cw.ns.repos.login_requests.get(F["request_id"]).status == "pending"


def test_expiry(cw):
    start(cw)
    cw.phone.last_auth()
    d = C["device"]["decision"]["expired"]
    at(cw, d["at"])
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == d["response"]["status"] and r.json == d["response"]["body"], r.json
    status_is(cw, "expired")
    k = C["complete"]
    r = call(cw, k["request"], body={})
    assert r.status_code == k["expired"]["status"] and r.json == k["expired"]["body"]


def test_resend_cancel_supersede_and_wrong_secret(cw):
    start(cw)
    rs = C["resend"]
    at(cw, rs["too_early"]["at"])
    r = call(cw, rs["request"])
    assert r.status_code == rs["too_early"]["status"] and r.json == rs["too_early"]["body"]
    assert r.headers["Retry-After"] == rs["too_early"]["retry_after"]
    at(cw, rs["ok"]["at"])
    r = call(cw, rs["request"])
    assert r.status_code == rs["ok"]["status"] and r.json == rs["ok"]["body"]
    ws = C["status"]["responses"]["wrong_secret"]
    r = call(cw, C["status"]["request"], headers={"X-Login-Secret": "x" * 43})
    assert r.status_code == ws["status"] and r.json == ws["body"]
    cn = C["cancel"]
    for _ in range(2):                                           # idempotent
        r = call(cw, cn["request"])
        assert r.status_code == cn["response"]["status"] and r.json == cn["response"]["body"]
    status_is(cw, "cancelled")


def test_superseded(cw):
    start(cw)
    r = cw.c.post("/api/v1/auth/phone/start", json=C["start"]["request"]["body"])     # a newer request (random ids)
    assert r.status_code == 200 and r.json["request_id"] != F["request_id"]
    status_is(cw, "superseded")


def test_totp_with_uv_false_then_code_and_email_recovery(cw):
    secret, codes = cw.enable_totp()
    start(cw)
    cw.phone.last_auth()
    d = C["device"]["decision"]["approve_no_uv"]
    at(cw, d["at"])
    r = device_post(cw, acct_bytes(cw, d["body"]))
    assert r.status_code == 200 and r.json == d["response"]["body"]
    k = C["complete"]
    r = call(cw, k["request"], body=k["bodies"]["first"])
    tp = k["totp"]
    assert r.status_code == tp["status"] and sorted(r.json) == tp["keys"], r.json
    assert r.json["totp_required"] is tp["totp_required"] and r.json["email_recovery"] is tp["email_recovery"]
    assert isinstance(r.json["challenge"], str) and r.json["challenge"]
    er = C["email_recovery"]
    r2 = call(cw, er["request"], body={"challenge": r.json["challenge"]})
    assert r2.status_code == er["response"]["status"] and sorted(r2.json) == er["response"]["keys"], r2.json
    status_is(cw, "awaiting_code")
    r = call(cw, k["request"], body={"code": "000000" if totp.code_at(secret, cw.clock.t) != "000000" else "111111"})
    assert r.status_code == k["wrong_code"]["status"] and r.json == k["wrong_code"]["body"]
    at(cw, 40)                     # the next 30 s step: the step the code was confirmed in is spent (replay guard)
    r = call(cw, k["request"], body={"code": totp.code_at(secret, cw.clock.t)})
    assert r.status_code == 200 and sorted(r.json) == k["token"]["keys"], r.json


def test_replaces_token_and_revoke_current(cw):
    start(cw)
    cw.phone.last_auth()
    d = C["device"]["decision"]["approve"]
    at(cw, d["at"])
    assert device_post(cw, acct_bytes(cw, d["body"])).status_code == 200
    k = C["complete"]
    old = cw.ns.services.tokens.issue_token_ex(cw.acct.id, {"send", "read"}, None, "Browser extension (old)")[0]
    r = call(cw, k["request"], body={"replaces_token": old})
    assert r.status_code == 200, r.json
    new = r.json["token"]
    rc = C["revoke_current"]
    assert cw.c.get("/api/v1/messages", headers={"Authorization": "Bearer " + old}).status_code == 401
    req = rc["request"]
    r = cw.c.open(req["path"], method=req["method"], headers={"Authorization": "Bearer " + new})
    assert r.status_code == rc["response"]["status"] and r.json == rc["response"]["body"]
    r = cw.c.open(req["path"], method=req["method"], headers={"Authorization": "Bearer " + new})
    assert r.status_code == rc["again"]["status"]


def test_disabled_answers(tmp_path):
    w = PhoneWorld(tmp_path, phone_signin_enabled=False)
    c = w.app.test_client()
    m = C["methods"]
    assert c.get(m["request"]["path"]).json == m["disabled"]["body"]
    r = c.post(C["start"]["request"]["path"], json=C["start"]["request"]["body"])
    assert r.status_code == C["start"]["disabled"]["status"] and r.json == C["start"]["disabled"]["body"]
    dv = C["device"]
    r = w.phone.dev.get(dv["pending"]["request"]["path"])
    assert r.status_code == dv["pending"]["disabled"]["status"] and r.json == dv["pending"]["disabled"]["body"]
    r = w.phone.dev.get(dv["view"]["request"]["path"])
    assert r.status_code == dv["view"]["disabled"]["status"] and r.json == dv["view"]["disabled"]["body"]
    body = dv["decision"]["approve"]["body"].encode()
    r = w.phone.dev.c.post(dv["decision"]["path"], data=body, headers=w.phone.dev.headers("POST", dv["decision"]["path"], body))
    assert r.status_code == dv["decision"]["disabled"]["status"] and r.json == dv["decision"]["disabled"]["body"]


def test_suspended_account_is_answered_like_a_phantom(cw):
    """No `suspended` status exists: a suspended account's start and status look exactly like any other pending request."""
    cw.ns.repos.accounts.set_phone_auth_suspended(cw.acct.id, C["now"] + 3600)
    start(cw)
    status_is(cw, "pending")
    cw.wait()
    assert not cw.phone.bells("auth")
    status_is(cw, "expired")
    assert set(C["status"]["statuses"]) >= {"pending", "expired"} and "suspended" not in C["status"]["statuses"]


def test_identifier_email_is_the_one_the_contract_uses():
    assert C["start"]["request"]["body"]["identifier"] == EMAIL
