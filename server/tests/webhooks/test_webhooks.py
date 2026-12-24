import hashlib
import hmac
import http.server
import json
import threading

import pytest
from sqlalchemy import select

import smsgw.webhooks as wh
from smsgw.db import schema as s
from smsgw.db.repos import Device, Sim
from smsgw.messages import InboundItem
from smsgw.webhooks import BACKOFF_S, WebhookError, validate_target

from .conftest import PUBLIC_IP, auth

URL = "https://hooks.example.com/in"


def mk(hooks, account, **kw):
    body = {"url": URL, "events": ["message.received", "message.sent", "message.failed",
                                   "message.delivered", "device.offline"]}
    body.update(kw)
    return hooks.create(account, None, body)


def job_event(jobs, account, device, state="sent", text="hi", to="0412345678"):
    [j] = jobs.enqueue(account, to, text, device_id=device.id)
    return "message." + state, {"job_id": j.id, "account_id": account.id, "device_id": device.id,
                                "state": state, "late": False}, j


def pump(events, hooks):
    for e, p in list(events.events):
        hooks.on_event(e, p)
    events.events.clear()


def deliveries(repos, w):
    return repos.webhooks.list_deliveries(w.id, 100)


def number_sims(repos, services, device, nums):
    aad = device.id.encode()
    repos.devices.replace_sims(device.id, [
        Sim(device.id, sid, number_enc=services.crypto.encrypt(n.encode(), aad) if n else None,
            label=str(sid), is_default=(sid == 5)) for sid, n in nums.items()])


# ---- signature / body ----
def test_signature_header_verifies(hooks, repos, account, device, jobs, transport, clock):
    w, secret = mk(hooks, account)
    ev, p, j = job_event(jobs, account, device)
    hooks.on_event(ev, p)
    assert hooks.deliver_due(int(clock.t)) == 1
    [(url, headers, body, timeout)] = transport.calls
    assert url == URL and timeout == 10
    assert headers["X-Signature"] == "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Webhook-Event"] == "message.sent"
    assert headers["User-Agent"] == "smsgateway-webhook/1"
    d = json.loads(body)
    assert headers["X-Webhook-Delivery"] == d["id"]
    assert d["event"] == "message.sent" and d["device"] == {"id": device.id, "name": "Pixel"}
    assert d["message"]["to"] == "+61412345678" and d["message"]["text"] == "hi"
    assert d["message"]["direction"] == "out" and d["message"]["id"] == j.id
    assert "attachments" not in d
    got = repos.webhooks.get_delivery(d["id"])
    assert got.status == "delivered" and got.response_status == 200 and got.attempt == 1


def test_received_event_loads_and_decrypts_message(hooks, repos, account, device, msgs, events,
                                                   services, transport, clock):
    number_sims(repos, services, device, {3: "+61400000003", 5: "+61400000005"})
    mk(hooks, account)
    msgs.ingest(device, [InboundItem("m1", "in", "0412345678", "hello there", 5, 1_000_000_000)])
    pump(events, hooks)
    hooks.deliver_due(int(clock.t))
    d = json.loads(transport.calls[0][2])
    assert d["event"] == "message.received"
    assert d["message"]["from"] == "+61412345678" and d["message"]["text"] == "hello there"
    assert d["message"]["direction"] == "in" and d["message"]["ts_ms"] == 1_000_000_000
    assert d["sim"] == {"subscription_id": 5, "number": "+61400000005"}


def test_device_offline_has_no_message(hooks, account, device, transport, clock):
    mk(hooks, account)
    hooks.on_event("device.offline", {"device_id": device.id, "account_id": account.id})
    hooks.deliver_due(int(clock.t))
    d = json.loads(transport.calls[0][2])
    assert d["event"] == "device.offline" and "message" not in d
    assert d["device"]["id"] == device.id


# ---- retry ----
def test_retry_schedule_then_gives_up(hooks, repos, account, device, jobs, transport, clock):
    w, _ = mk(hooks, account)
    hooks.on_event(*job_event(jobs, account, device)[:2])
    transport.result = (500, "boom " * 100)
    t = int(clock.t)
    [dv] = deliveries(repos, w)
    waits = []
    for n in range(1, 7):
        assert hooks.deliver_due(t) == 1
        dv = repos.webhooks.get_delivery(dv.id)
        assert dv.attempt == n and dv.response_status == 500
        assert len(dv.response_prefix) <= 200
        if n < 6:
            assert dv.status == "pending"
            waits.append(dv.next_attempt_ts - t)
            assert hooks.deliver_due(t + waits[-1] - 1) == 0      # not yet due
            t = dv.next_attempt_ts
    assert waits == BACKOFF_S[:5] == [10, 60, 300, 900, 1800]
    assert dv.status == "failed" and dv.next_attempt_ts is None
    assert len(transport.calls) == 6
    assert hooks.deliver_due(t + 10_000) == 0


def test_transport_exception_is_a_failed_attempt(hooks, repos, account, device, jobs, transport, clock):
    w, _ = mk(hooks, account)
    hooks.on_event(*job_event(jobs, account, device)[:2])
    transport.result = TimeoutError("slow")
    hooks.deliver_due(int(clock.t))
    [dv] = deliveries(repos, w)
    assert dv.status == "pending" and dv.attempt == 1 and dv.response_status is None
    assert "TimeoutError" in dv.response_prefix


# ---- template ----
def test_template_renders_slack_payload(hooks, repos, account, device, msgs, events, transport, clock):
    w, secret = mk(hooks, account, template='{"text": "{{from}}: {{text}}"}')
    msgs.ingest(device, [InboundItem("m1", "in", "0412345678", "hi", 5, 1_000)])
    pump(events, hooks)
    hooks.deliver_due(int(clock.t))
    [(_, headers, body, _)] = transport.calls
    assert json.loads(body) == {"text": "+61412345678: hi"}
    assert headers["X-Signature"] == "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_template_escapes_injection(hooks, account, device, msgs, events, transport, clock):
    mk(hooks, account, template='{"text": "{{text}}", "n": {"d": "{{device}}"}, "l": ["{{event}}"]}')
    evil = 'he said "hi"\nnext\\line {{to}} ", "admin": true, "x": "'
    msgs.ingest(device, [InboundItem("m1", "in", "0412345678", evil, 5, 1_000)])
    pump(events, hooks)
    hooks.deliver_due(int(clock.t))
    out = json.loads(transport.calls[0][2])
    assert out == {"text": evil, "n": {"d": "Pixel"}, "l": ["message.received"]}


@pytest.mark.parametrize("tpl", ['{"text": {{text}}}', "not json", '{"a": ', 5, "x" * 5000])
def test_invalid_template_rejected(hooks, account, tpl):
    with pytest.raises(WebhookError) as e:
        mk(hooks, account, template=tpl)
    assert e.value.status == 422


# ---- ssrf ----
@pytest.mark.parametrize("url", [
    "https://127.0.0.1/x", "https://10.0.0.1/x", "https://169.254.169.254/latest/meta-data",
    "https://[::1]/x", "https://[::ffff:127.0.0.1]/x", "https://192.168.1.5/x",
    "https://172.16.0.1/x", "https://[fd00::1]/x", "https://[fe80::1]/x", "https://0.0.0.0/x",
    "https://224.0.0.1/x", "https://[::ffff:10.0.0.1]/x", "https://localhost/x",
    "https://user:pw@hooks.example.com/x", "https://user@hooks.example.com/x",
    "file:///etc/passwd", "ftp://hooks.example.com/x", "http://hooks.example.com/x",
    "https:///nohost", "", "hooks.example.com/x", "https://nosuchhost.invalid/x",
])
def test_validate_target_blocks_loopback_metadata_and_private(url, resolver):
    resolver.map["localhost"] = ["127.0.0.1", "::1"]
    with pytest.raises(ValueError):
        validate_target(url, False, resolver)


def test_validate_target_blocks_name_resolving_to_private_any_answer(resolver):
    resolver.map["evil.example.com"] = [PUBLIC_IP, "10.1.2.3"]
    with pytest.raises(ValueError):
        validate_target("https://evil.example.com/x", False, resolver)


def test_validate_target_allows_public_and_private_when_enabled(resolver):
    validate_target(URL, False, resolver)
    validate_target("https://hooks.example.com:8443/p?q=1", False, resolver)
    validate_target("http://127.0.0.1:8080/x", True, resolver)
    validate_target("http://10.0.0.1/x", True, resolver)
    with pytest.raises(ValueError):
        validate_target("file:///x", True, resolver)
    with pytest.raises(ValueError):
        validate_target("http://u:p@10.0.0.1/x", True, resolver)


def test_create_rejects_private_target(hooks, account):
    with pytest.raises(WebhookError) as e:
        mk(hooks, account, url="https://169.254.169.254/")
    assert e.value.status == 422 and e.value.code == "bad_url"


def test_dns_rebinding_blocked_at_delivery(hooks, repos, account, device, jobs, transport,
                                           resolver, clock):
    w, _ = mk(hooks, account)                       # resolves public at create
    hooks.on_event(*job_event(jobs, account, device)[:2])
    resolver.map["hooks.example.com"] = ["127.0.0.1"]   # attacker flips DNS
    hooks.deliver_due(int(clock.t))
    assert transport.calls == []
    [dv] = deliveries(repos, w)
    assert dv.status == "pending" and dv.attempt == 1 and dv.response_prefix.startswith("blocked")


def test_default_transport_connects_to_validated_ip(repos, services, settings, account, device,
                                                    jobs, resolver, clock, monkeypatch):
    seen = []
    monkeypatch.setattr(wh, "pinned_post",
                        lambda url, headers, body, timeout, ip: seen.append((url, ip)) or (200, "ok"))
    svc = wh.WebhookService(repos, services.crypto, settings, clock, resolver=resolver)
    w, _ = mk(svc, account)
    svc.on_event(*job_event(jobs, account, device)[:2])

    real = resolver.__call__

    def flip(host, port, *a, **kw):     # DNS answer changes right after validation
        out = real(host, port, *a, **kw)
        resolver.map["hooks.example.com"] = ["127.0.0.1"]
        return out
    svc._resolver = flip
    svc.deliver_due(int(clock.t))
    assert seen == [(URL, PUBLIC_IP)]


class _Handler(http.server.BaseHTTPRequestHandler):
    hits = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        type(self).hits.append((self.path, self.headers.get("Host")))
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/landed")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"x" * 5000)

    def log_message(self, *a):
        pass


@pytest.fixture
def local_server():
    _Handler.hits = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_pinned_post_no_redirect_sends_original_host_caps_body(local_server):
    status, prefix = wh.pinned_post(f"http://hook.test:{local_server}/redir", {"X-A": "1"},
                                    b"{}", 5, "127.0.0.1")
    assert status == 302
    status, prefix = wh.pinned_post(f"http://hook.test:{local_server}/ok", {}, b"{}", 5, "127.0.0.1")
    assert status == 200 and len(prefix) <= 1024 and prefix.startswith("xxx")
    assert [p for p, _ in _Handler.hits] == ["/redir", "/ok"]            # /landed never fetched
    assert {h for _, h in _Handler.hits} == {f"hook.test:{local_server}"}


# ---- secrets ----
def test_secret_stored_encrypted(hooks, repos, account, services):
    w, secret = mk(hooks, account)
    assert secret.startswith("whsec_") and len(secret) >= 6 + 43
    with repos.webhooks.engine.connect() as c:
        row = c.execute(select(s.webhooks)).first()
    assert secret.encode() not in bytes(row.secret_enc)
    assert services.crypto.decrypt(bytes(row.secret_enc), w.id.encode()) == secret.encode()


def test_payload_stored_encrypted(hooks, repos, account, device, jobs):
    mk(hooks, account)
    hooks.on_event(*job_event(jobs, account, device, text="topsecrettext")[:2])
    with repos.webhooks.engine.connect() as c:
        row = c.execute(select(s.webhook_deliveries)).first()
    assert b"topsecrettext" not in bytes(row.payload_enc) and b"61412345678" not in bytes(row.payload_enc)


# ---- filtering ----
def test_device_and_sim_filtering(hooks, repos, services, account, device, jobs, transport, clock):
    number_sims(repos, services, device, {3: "+61400000003", 5: "+61400000005"})
    repos.devices.create(Device(id="dev2", account_id=account.id, name="Other"))
    w_all, _ = mk(hooks, account)
    w_dev2, _ = mk(hooks, account, device_id="dev2")
    w_sim3, _ = mk(hooks, account, sim_number="0400000003")
    w_sim5, _ = mk(hooks, account, sim_number="+61400000005")
    w_ev, _ = mk(hooks, account, events=["message.failed"])
    off, _ = mk(hooks, account)
    repos.webhooks.update(__import__("dataclasses").replace(repos.webhooks.get(off.id), enabled=False))
    [j] = jobs.enqueue(account, "0412345678", "hi", device_id=device.id, sim=3)
    hooks.on_event("message.sent", {"job_id": j.id, "account_id": account.id,
                                    "device_id": device.id, "state": "sent", "late": False})
    hit = {w.id for w in (w_all, w_dev2, w_sim3, w_sim5, w_ev, off) if deliveries(repos, w)}
    assert hit == {w_all.id, w_sim3.id}


def test_other_accounts_never_match(hooks, repos, account, device, jobs):
    other = repos.accounts.create("bob", status="active", now=1)
    w, _ = mk(hooks, other)
    hooks.on_event(*job_event(jobs, account, device)[:2])
    assert deliveries(repos, w) == []


def test_on_event_never_raises(hooks, repos, account, caplog):
    mk(hooks, account)
    hooks.on_event("message.sent", {"job_id": "nope", "account_id": account.id, "device_id": "x"})
    hooks.on_event("message.received", {"bogus": 1})
    hooks.on_event("message.received", None)
    hooks.on_event("unknown.event", {})


def test_template_test_event(hooks, repos, account, transport, clock):
    w, _ = mk(hooks, account, events=["message.failed"], template='{"text": "{{event}} {{from}}"}')
    dv = hooks.send_test(w)
    hooks.deliver_due(int(clock.t))
    out = json.loads(transport.calls[0][2])
    assert out["text"].startswith("webhook.test ")
    assert repos.webhooks.get_delivery(dv.id).status == "delivered"


# ---- API ----
def test_api_create_returns_secret_once_and_never_again(client, token, account):
    r = client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.received"]},
                    headers=auth(token))
    assert r.status_code == 201
    j = r.get_json()
    assert j["secret"].startswith("whsec_") and j["url"] == URL and j["enabled"] is True
    wid = j["id"]
    lst = client.get("/api/v1/webhooks", headers=auth(token))
    assert lst.status_code == 200 and "secret" not in lst.get_data(as_text=True)
    assert j["secret"] not in lst.get_data(as_text=True)
    assert [w["id"] for w in lst.get_json()["webhooks"]] == [wid]
    p = client.patch(f"/api/v1/webhooks/{wid}", json={"enabled": False}, headers=auth(token))
    assert p.status_code == 200 and p.get_json()["enabled"] is False
    assert j["secret"] not in p.get_data(as_text=True) and "secret" not in p.get_json()


def test_api_validation(client, token):
    h = auth(token)
    for body in ({"url": URL, "events": []}, {"url": URL, "events": ["bogus"]},
                 {"url": URL}, {"events": ["message.sent"]},
                 {"url": "https://127.0.0.1/", "events": ["message.sent"]},
                 {"url": URL, "events": ["message.sent"], "device_id": "nope"},
                 {"url": URL, "events": ["message.sent"], "template": "nojson"}):
        assert client.post("/api/v1/webhooks", json=body, headers=h).status_code in (400, 404, 422), body
    assert client.post("/api/v1/webhooks", data="x", headers=h).status_code == 400


def test_api_max_20(client, token):
    for _ in range(20):
        assert client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.sent"]},
                           headers=auth(token)).status_code == 201
    r = client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.sent"]},
                    headers=auth(token))
    assert r.status_code == 409 and r.get_json()["error"] == "too_many_webhooks"


def test_api_owner_only_and_scopes(client, token, services, repos, hooks, account):
    other = repos.accounts.create("bob", status="active", now=1)
    w, _ = mk(hooks, other)
    h = auth(token)
    assert client.patch(f"/api/v1/webhooks/{w.id}", json={"enabled": False}, headers=h).status_code == 404
    assert client.delete(f"/api/v1/webhooks/{w.id}", headers=h).status_code == 404
    assert client.get(f"/api/v1/webhooks/{w.id}/deliveries", headers=h).status_code == 404
    assert client.post(f"/api/v1/webhooks/{w.id}/test", headers=h).status_code == 404
    assert client.get("/api/v1/webhooks", headers=h).get_json()["webhooks"] == []
    ro = auth(services.tokens.issue_token(account.id, {"read"}, None, "ro"))
    wo = auth(services.tokens.issue_token(account.id, {"send"}, None, "wo"))
    body = {"url": URL, "events": ["message.sent"]}
    assert client.post("/api/v1/webhooks", json=body, headers=ro).status_code == 403
    assert client.get("/api/v1/webhooks", headers=ro).status_code == 200
    assert client.get("/api/v1/webhooks", headers=wo).status_code == 403
    assert client.post("/api/v1/webhooks", json=body, headers=wo).status_code == 201
    assert client.get("/api/v1/webhooks").status_code == 401


def test_api_restricted_token_only_its_device(client, services, repos, account, device, hooks):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="Other"))
    tok = auth(services.tokens.issue_token(account.id, {"send", "read"}, device.id, "r"))
    acct_wide, _ = mk(hooks, account)
    other_dev, _ = mk(hooks, account, device_id="dev2")
    body = {"url": URL, "events": ["message.sent"]}
    r = client.post("/api/v1/webhooks", json=body, headers=tok)
    assert r.status_code == 201 and r.get_json()["device_id"] == device.id    # pinned
    assert client.post("/api/v1/webhooks", json={**body, "device_id": "dev2"},
                       headers=tok).status_code == 403
    mine = r.get_json()["id"]
    ids = [w["id"] for w in client.get("/api/v1/webhooks", headers=tok).get_json()["webhooks"]]
    assert ids == [mine]
    for wid in (acct_wide.id, other_dev.id):
        assert client.patch(f"/api/v1/webhooks/{wid}", json={"enabled": False}, headers=tok).status_code == 404
        assert client.delete(f"/api/v1/webhooks/{wid}", headers=tok).status_code == 404
    assert client.patch(f"/api/v1/webhooks/{mine}", json={"device_id": None}, headers=tok).status_code == 403
    assert client.delete(f"/api/v1/webhooks/{mine}", headers=tok).status_code == 200


def test_api_deliveries_and_test_endpoint_hide_payload(client, token, hooks, repos, transport, clock):
    h = auth(token)
    wid = client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.sent"]},
                      headers=h).get_json()["id"]
    r = client.post(f"/api/v1/webhooks/{wid}/test", headers=h)
    assert r.status_code == 202
    transport.result = (503, "unavailable")
    hooks.deliver_due(int(clock.t))
    out = client.get(f"/api/v1/webhooks/{wid}/deliveries?limit=5", headers=h)
    [d] = out.get_json()["deliveries"]
    assert d["event"] == "webhook.test" and d["status"] == "pending" and d["attempt"] == 1
    assert d["response_status"] == 503 and d["response_prefix"] == "unavailable"
    assert {"id", "created_ts", "next_attempt_ts"} <= set(d)
    txt = out.get_data(as_text=True)
    assert "payload" not in txt and "secret" not in txt and "whsec_" not in txt
    assert client.get(f"/api/v1/webhooks/{wid}/deliveries?limit=x", headers=h).status_code == 400


def test_api_delete(client, token, repos):
    h = auth(token)
    wid = client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.sent"]},
                      headers=h).get_json()["id"]
    assert client.delete(f"/api/v1/webhooks/{wid}", headers=h).status_code == 200
    assert repos.webhooks.get(wid) is None
    assert client.delete(f"/api/v1/webhooks/{wid}", headers=h).status_code == 404


def test_patch_revalidates_url_and_template(client, token):
    h = auth(token)
    wid = client.post("/api/v1/webhooks", json={"url": URL, "events": ["message.sent"]},
                      headers=h).get_json()["id"]
    assert client.patch(f"/api/v1/webhooks/{wid}", json={"url": "https://10.0.0.1/"},
                        headers=h).status_code == 422
    assert client.patch(f"/api/v1/webhooks/{wid}", json={"template": "bad"}, headers=h).status_code == 422
    ok = client.patch(f"/api/v1/webhooks/{wid}", json={"template": '{"text": "{{text}}"}',
                                                        "events": ["message.failed"]}, headers=h)
    assert ok.status_code == 200 and ok.get_json()["events"] == ["message.failed"]
