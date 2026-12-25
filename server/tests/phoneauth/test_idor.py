"""Cross-account IDOR matrix for the phone sign-in routes (referenced from tests/test_idor_matrix.py). Bob has a pending
request; Alice (browser session, API token, her own browser's request + secret, her own signed phone) hits every
request-id route with Bob's request id. Every call is 403/404/409, nothing leaks Bob's number or state, Bob's request is
untouched."""
import json

from .conftest import EMAIL, PhoneWorld

ROUTES = ["/api/v1/auth/phone/<request_id>/status", "/api/v1/auth/phone/<request_id>/resend",
          "/api/v1/auth/phone/<request_id>/cancel", "/api/v1/auth/phone/<request_id>/complete",
          "/api/v1/device/auth/<request_id>", "/api/v1/device/auth/<request_id>/decision",
          # the extension's phone grant (same service, client kind oauth): its cross-account matrix is
          # tests/oauth/test_phone_grant.py::test_alice_cannot_touch_bobs_extension_request
          "/oauth/phone/<request_id>/status", "/oauth/phone/<request_id>/cancel", "/oauth/phone/<request_id>/complete"]


def test_alice_cannot_touch_bobs_request(pw):
    bob_c, bob_h, bob_phone = pw.user("bob", "bob@example.com")
    bob_browser = pw.browser()
    bob_browser.start("bob@example.com")
    bob_ring = bob_phone.last_auth()
    rid = bob_browser.rid
    mine = pw.browser()
    mine.start(EMAIL)                                         # Alice's own request + secret
    tok = pw.user_client.post("/api/v1/tokens", headers=pw.user_csrf, json={"scopes": ["read", "send"]}).json["token"]
    leaks = [bob_ring["st"], bob_browser.secret, str(bob_ring["n"]) + ",", '"n": ' + str(bob_ring["n"]), "bob@example.com"]
    calls = []
    for c, extra in ((pw.user_client, dict(pw.user_csrf)), (pw.app.test_client(), {"Authorization": "Bearer " + tok}),
                     (mine.c, {})):
        h = {**extra, "X-Login-Secret": mine.secret}
        calls += [c.get(f"/api/v1/auth/phone/{rid}/status", headers=h),
                  c.post(f"/api/v1/auth/phone/{rid}/resend", headers=h),
                  c.post(f"/api/v1/auth/phone/{rid}/cancel", headers=h),
                  c.post(f"/api/v1/auth/phone/{rid}/complete", json={}, headers=h)]
    calls.append(pw.phone.dev.get(f"/api/v1/device/auth/{rid}"))
    for acct_id in (bob_ring["aid"], pw.acct.id):
        calls.append(pw.phone.decide(dict(bob_ring), account_id=acct_id))
    for r in calls:
        assert r.status_code in (403, 404, 409, 429), (r.request.path, r.status_code)
        body = r.get_data(as_text=True)
        for s in leaks:
            assert s not in body, (r.request.path, s)
    req = pw.ns.repos.login_requests.get(rid)
    assert req.status == "pending" and req.rings == 1
    assert not pw.ns.repos.login_requests.target(rid, bob_phone.dev.device_id).used
    assert bob_phone.decide(bob_ring).json == {"status": "approved"}
    # Bob's approval does not let Alice's browser complete Bob's request even with Bob's secret but Alice's cookie jar
    r = mine.c.post(f"/api/v1/auth/phone/{rid}/complete", json={}, headers={"X-Login-Secret": bob_browser.secret})
    assert r.status_code == 403 and r.json == {"error": "binding_mismatch"}
    assert bob_browser.complete().json["account"]["username"] == "bob"


def test_route_list_matches_the_app(pw):
    rules = {r.rule for r in pw.app.url_map.iter_rules() if "<request_id>" in r.rule}
    assert rules == set(ROUTES)
