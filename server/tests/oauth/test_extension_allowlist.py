"""Spec §6.3 (+ §8.2: GET /api/v1/events, roadmap E1: POST /api/v1/attachments): an extension token reaches exactly the allow-listed (method, route) pairs. Walks EVERY registered /api/v1 route and
method with a valid, freshly signed extension token: a new route is denied until it is added to EXTENSION_ROUTES on purpose."""
import re

from smsgw.api.admin import EXTENSION_ROUTES

DENIED = {"error": "extension_token_route_not_allowed"}
EXPECTED = {("POST", "/api/v1/messages"), ("GET", "/api/v1/messages"), ("GET", "/api/v1/messages/<job_id>"),
            ("GET", "/api/v1/conversations"), ("GET", "/api/v1/contacts"), ("GET", "/api/v1/devices"),
            ("DELETE", "/api/v1/tokens/current"), ("GET", "/api/v1/events"), ("POST", "/api/v1/attachments")}


def test_the_allow_list_is_exactly_the_spec_table():
    assert set(EXTENSION_ROUTES) == EXPECTED


def test_every_api_v1_route_and_method(w, ext):
    ext.register()
    allowed, denied = set(), set()
    rules = sorted((r.rule, m) for r in w.app.url_map.iter_rules() if r.rule.startswith("/api/v1")
                   for m in (r.methods or set()) - {"HEAD", "OPTIONS"})
    assert len(rules) > 100
    for rule, method in rules:
        if (method, rule) == ("DELETE", "/api/v1/tokens/current"):
            continue                                            # signs the token out: checked last
        if (method, rule) == ("GET", "/api/v1/events"):
            r = ext.call(method, rule, buffered=False)           # a stream: never read to its end
            (allowed if r.status_code == 200 else denied).add((method, rule))
            r.close()
            continue
        path = re.sub(r"<(?:[a-z]+:)?([a-z_]+)>", lambda m: "0" if m.group(1) == "ordinal" else "f" * 32, rule)
        r = ext.call(method, path, {} if method in ("POST", "PUT", "PATCH") else None)
        assert r.status_code != 401, (method, rule, r.json)      # the proof itself was always good
        (denied if r.status_code == 403 and r.get_json(silent=True) == DENIED else allowed).add((method, rule))
    r = ext.call("DELETE", "/api/v1/tokens/current")
    assert r.status_code == 200
    allowed.add(("DELETE", "/api/v1/tokens/current"))
    assert allowed == EXPECTED, sorted(allowed ^ EXPECTED)


def test_allowed_routes_work_and_contacts_stay_read_only(w, ext):
    ext.register()
    for path in ("/api/v1/messages", "/api/v1/conversations", "/api/v1/contacts", "/api/v1/contacts?q=a&limit=5",
                 "/api/v1/devices"):
        assert ext.call("GET", path).status_code == 200, path
    assert ext.call("POST", "/api/v1/contacts", {"name": "x", "numbers": [{"number": "+61400999111"}]}).json == DENIED
    assert ext.call("DELETE", "/api/v1/contacts", {"confirm": "delete"}).json == DENIED
    r = ext.call("POST", "/api/v1/messages", {"to": "+61412345678", "text": "hi"})
    assert r.status_code == 202
    assert ext.call("GET", "/api/v1/messages/" + r.json["jobs"][0]["id"]).status_code == 200
    r = ext.call("POST", "/api/v1/messages", {"to": "+61412345678", "text": "", "attachments": ["a" * 32]})
    assert r.status_code == 409 and r.json["error"] == "device_lacks_mms"     # MMS: the normal checks (test_extension_attachments.py)
    r = ext.call("POST", "/api/v1/messages", {"to": "+61412345678", "text": "x", "subject": "s", "attachments": ["a" * 32]})
    assert r.status_code == 403 and r.json == DENIED                      # text + attachments only: no subject
    r = ext.call("GET", "/api/v1/events", buffered=False)              # §8.2: allowed, filtered (test_extension_events.py)
    assert r.status_code == 200 and r.mimetype == "text/event-stream"
    r.close()
    assert ext.call("GET", "/api/v1/tokens").json == DENIED


def test_non_api_routes_are_denied_too(w, ext):
    ext.register()
    for method, path in (("POST", "/oauth/phone/start"), ("GET", "/oauth/phone/" + "A" * 22 + "/status"),
                         ("POST", "/oauth/phone/" + "A" * 22 + "/complete"), ("POST", "/oauth/phone/" + "A" * 22 + "/cancel"),
                         ("POST", "/oauth/token"), ("GET", "/healthz"), ("POST", "/api/v1/auth/logout")):
        r = ext.call(method, path, {} if method == "POST" else None)
        assert r.status_code == 403 and r.json == DENIED, path


def test_api_tokens_are_not_restricted(w):
    tok = w.token(["read", "send"])
    c = w.app.test_client()
    assert c.get("/api/v1/search?q=x", headers=tok).status_code == 200
    assert c.get("/api/v1/webhooks", headers=dict(tok, Origin="https://evil.example")).status_code == 200
