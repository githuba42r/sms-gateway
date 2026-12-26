"""Task 32: an invitation link authorises exactly one claim by ANY verified Google account."""
import json
import re
import threading
from types import SimpleNamespace

import pytest

from e2e_helpers import admin_session, make_app
from jobs.conftest import Clock
from smsgw.db.repos import Conflict, GoogleLink
from smsgw.mail import FakeMailer

LINK = re.compile(r"https?://sms\.example\.com/invite/([A-Za-z0-9_-]+)")
COOKIE_HTTP = "smsgw_invite_claim"
COOKIE = "__Host-smsgw_invite_claim"                      # the default build() is https: the prefixed name
CFG = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "p-proj1.firebaseapp.com", "appId": "1:123456:web:abcdef",
       "projectId": "p-proj1"}
GOOGLE = {"email": "gina@gmail.com", "email_verified": True}


def build(tmp_path, *, smtp=True, https=True, **settings):
    clock = Clock()
    fm = FakeMailer() if smtp else None
    claims = {}                                            # id_token -> claims, set per test
    st = {"signup_enabled": False, "firebase_project_id": "p", "identity_provider": "firebase"}
    if not https:
        st["public_url"] = "http://sms.example.com"
    st.update(settings)
    app, *_ = make_app(tmp_path, clock, mailer=fm, settings=st,
                       firebase_verifier=lambda t, r, audience: {"aud": audience, **claims[t]})
    admin = app.test_client()
    csrf = admin_session(admin)
    ns = app.extensions["smsgw"]
    w = SimpleNamespace(app=app, clock=clock, fm=fm, admin=admin, csrf=csrf, ns=ns, repos=ns.repos, claims=claims,
                        deliver=lambda: ns.services.mail.deliver_due(clock.t))
    claims["tok-gina"] = {"user_id": "g-gina", **GOOGLE}
    return w


def invite(w, username="ivy", email="ivy@example.com"):
    r = w.admin.post("/api/v1/admin/users", headers=w.csrf, json={"username": username, "email": email, "role": "user"})
    assert r.status_code == 201
    if "invite_link" in r.json:
        return r.json["id"], r.json["invite_link"].rsplit("/", 1)[1]
    w.deliver()
    for m in reversed(w.fm.to(email)):
        f = LINK.search(m["text"])
        if f:
            return r.json["id"], f.group(1)
    raise AssertionError("no link")


def claim(client, token):
    return client.post("/api/v1/auth/invite/claim", json={"token": token})


def google_login(client, id_token="tok-gina"):
    return client.post("/api/v1/auth/login/firebase", json={"id_token": id_token})


def cookie_header(r, name=COOKIE):
    return [h for h in r.headers.getlist("Set-Cookie") if h.startswith(name + "=")]


# ---------------- claim endpoint ----------------
def test_claim_valid_sets_signed_cookie_and_does_not_consume(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    anon = w.app.test_client()
    r = claim(anon, tok)
    assert r.status_code == 200 and r.json == {"ok": True, "masked_email": "i***@example.com", "next": "/login"}
    ck = cookie_header(r)
    assert len(ck) == 1
    h = ck[0]
    assert "HttpOnly" in h and "SameSite=Lax" in h and "Max-Age=600" in h and "Path=/" in h and "Secure" in h
    value = h.split(";")[0].split("=", 1)[1]
    assert tok not in value and tok not in r.get_data(as_text=True)          # never the raw token
    # the token is untouched: the password route still works
    assert w.repos.account_tokens.live_by_id(
        w.repos.account_tokens.live_by_hash(__import__("hashlib").sha256(tok.encode()).hexdigest(), ("invite",), 0).id,
        "invite", 0) is not None
    assert w.repos.accounts.get(uid).status == "invited"


def test_claim_cookie_not_secure_over_http(tmp_path):
    w = build(tmp_path, https=False)
    _, tok = invite(w)
    r = claim(w.app.test_client(), tok)
    assert not cookie_header(r)                                                   # the __Host- name is https only
    h = cookie_header(r, COOKIE_HTTP)[0]
    assert "Secure" not in h and "HttpOnly" in h and "SameSite=Lax" in h and "Max-Age=600" in h


def test_claim_dead_tokens_are_refused_like_the_invite_page(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    uid, old = invite(w)
    assert claim(anon, "A" * 43).status_code == 400                      # unknown
    assert claim(anon, "short").status_code == 400
    assert claim(anon, 12345).status_code == 400
    r = claim(anon, "A" * 43)
    assert r.json == {"error": "invalid_or_expired", "detail": "this link is invalid, already used or has expired"}
    assert not cookie_header(r)
    # resent -> old link dead, new one fine
    w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf)
    w.deliver()
    new = [LINK.search(m["text"]).group(1) for m in w.fm.to("ivy@example.com")][-1]
    assert new != old and claim(anon, old).status_code == 400
    assert claim(anon, new).status_code == 200
    # expired
    w.clock.t += 8 * 86400
    assert claim(anon, new).status_code == 400


def test_claim_refused_when_used_revoked_or_account_not_invited(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    uid, tok = invite(w)
    assert anon.post("/api/v1/auth/invite/accept", json={"token": tok, "password": "another long passphrase"}).status_code == 200
    assert claim(anon, tok).status_code == 400                           # used
    uid2, tok2 = invite(w, "kai", "kai@example.com")
    w.admin.delete(f"/api/v1/admin/users/{uid2}/invite", headers=w.csrf)
    assert claim(anon, tok2).status_code == 400                          # revoked
    uid3, tok3 = invite(w, "lee", "lee@example.com")
    w.repos.accounts.set_status(uid3, "disabled")                        # not (or no longer) invited
    assert claim(anon, tok3).status_code == 400


def test_claim_is_json_only_and_rate_limited(tmp_path):
    w = build(tmp_path)
    _, tok = invite(w)
    anon = w.app.test_client()
    r = anon.post("/api/v1/auth/invite/claim", data={"token": tok})
    assert r.status_code == 400 and not cookie_header(r)
    r = anon.post("/api/v1/auth/invite/claim", query_string={"token": tok})
    assert r.status_code == 400
    assert anon.get("/api/v1/auth/invite/claim").status_code == 405
    codes = [claim(anon, tok).status_code for _ in range(22)]
    assert codes[:18].count(200) == 18 and codes[-1] == 429               # 20/hour per IP (2 refusals already spent)


def test_claim_needs_no_csrf_even_for_a_signed_in_admin_and_cancel_clears(tmp_path):
    w = build(tmp_path)
    _, tok = invite(w)
    assert claim(w.admin, tok).status_code == 200                        # admin session cookie, no CSRF header
    r = w.admin.delete("/api/v1/auth/invite/claim")
    assert r.status_code == 200 and r.json == {"ok": True}
    h = cookie_header(r)[0]
    assert "Max-Age=0" in h or "Expires=Thu, 01 Jan 1970" in h


def test_second_claim_replaces_the_first(tmp_path):
    w = build(tmp_path)
    uid1, t1 = invite(w)
    uid2, t2 = invite(w, "kai", "kai@example.com")
    c = w.app.test_client()
    claim(c, t1)
    claim(c, t2)
    assert w.ns.services.claims.verify(c.get_cookie(COOKIE).value).account_id == uid2


# ---------------- google login with a claim ----------------
def claimed_client(w, tok):
    c = w.app.test_client()
    assert claim(c, tok).status_code == 200
    return c


def test_different_verified_google_email_links_and_activates(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    r = google_login(c)
    assert r.status_code == 200 and r.json["account"]["username"] == "ivy"
    a = w.repos.accounts.get(uid)
    assert (a.status, a.password_hash) == ("active", None) and w.repos.accounts.by_google_uid("g-gina").id == uid
    (link,) = w.repos.google_links.list_for_account(uid)                    # the link is recorded, with the Google email
    assert (link.uid, link.via) == ("g-gina", "invitation") and w.ns.services.links.email(link) == "gina@gmail.com"
    assert link.email_enc and b"gina" not in link.email_enc
    assert [e["detail"] for e in w.ns.services.audit.list(action="google.linked")] == ["via=invitation"]
    assert a.email == "ivy@example.com" and a.email_verified is True       # emailed invitation; Google email NOT copied
    assert cookie_header(r) and ("Max-Age=0" in cookie_header(r)[0] or "1970" in cookie_header(r)[0])
    # token consumed: the link no longer works, and later logins match by uid
    anon = w.app.test_client()
    assert claim(anon, tok).status_code == 400
    assert google_login(w.app.test_client()).status_code == 200


def test_email_verified_follows_whether_the_invitation_was_emailed(tmp_path):
    w = build(tmp_path, smtp=False)
    uid, tok = invite(w)
    assert google_login(claimed_client(w, tok)).status_code == 200
    assert w.repos.accounts.get(uid).email_verified is False


def test_unverified_google_email_never_links(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    w.claims["tok-gina"] = {"user_id": "g-gina", "email": "gina@gmail.com", "email_verified": False}
    c = claimed_client(w, tok)
    r = google_login(c)
    assert r.status_code == 403 and r.json["error"] == "google_email_unverified"
    assert w.repos.accounts.get(uid).status == "invited"
    assert cookie_header(r)                                                # terminal: claim cleared
    for bad in ({"user_id": "g-gina", "email": "gina@gmail.com"}, {"user_id": "g-gina", "email_verified": "true"}):
        w.claims["tok-gina"] = bad
        assert google_login(claimed_client(w, tok)).json["error"] == "google_email_unverified"
    assert w.repos.accounts.get(uid).status == "invited"
    # and the token was not burned: a verified retry works
    w.claims["tok-gina"] = {"user_id": "g-gina", **GOOGLE}
    assert google_login(claimed_client(w, tok)).status_code == 200


def test_tampered_forged_and_expired_cookies_are_ignored_and_cleared(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    good = claim(w.app.test_client(), tok)
    value = cookie_header(good)[0].split(";")[0].split("=", 1)[1]
    for bad in (value[:-2] + ("AA" if not value.endswith("AA") else "BB"), "garbage", "a.b", value.split(".")[0] + ".",
                json.dumps({"a": uid})):
        c = w.app.test_client()
        c.set_cookie(COOKIE, bad)
        r = google_login(c)
        assert r.status_code == 403 and r.json["error"] == "signup_disabled"   # as if there were no claim
        assert cookie_header(r), bad
        assert w.repos.accounts.get(uid).status == "invited"
    c = w.app.test_client()
    c.set_cookie(COOKIE, value)
    w.clock.t += 601                                                           # claim lifetime is 10 minutes
    r = google_login(c)
    assert r.json["error"] == "signup_disabled" and w.repos.accounts.get(uid).status == "invited"


def test_cookie_signed_with_another_purpose_is_rejected(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    acct = w.repos.accounts.get(uid)
    forged = w.ns.services.twofactor.issue_challenge(acct)                    # a valid half-login challenge value
    c = w.app.test_client()
    c.set_cookie(COOKIE, forged)
    assert google_login(c).json["error"] == "signup_disabled"


def test_replaced_token_between_claim_and_login_is_invitation_expired(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf)            # resend replaces it
    r = google_login(c)
    assert r.status_code == 403 and r.json["error"] == "invitation_expired" and cookie_header(r)
    assert w.repos.accounts.get(uid).status == "invited"


@pytest.mark.parametrize("how", ["revoked", "token_revoked", "used", "not_invited"])
def test_dead_invitation_between_claim_and_login(tmp_path, how):
    w = build(tmp_path)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    if how == "revoked":
        w.admin.delete(f"/api/v1/admin/users/{uid}/invite", headers=w.csrf)
    elif how == "token_revoked":
        w.repos.account_tokens.revoke(uid, "invite", 0)
    elif how == "used":
        w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": "another long passphrase"})
    else:
        w.repos.accounts.set_status(uid, "disabled")
    r = google_login(c)
    assert r.status_code == 403 and r.json["error"] == "invitation_expired"
    acct = w.repos.accounts.get(uid)
    assert acct is None or not acct.google_linked


@pytest.mark.parametrize("owner_role", ["user", "admin"])
def test_claim_with_a_uid_linked_elsewhere_is_refused_and_keeps_the_invitation(tmp_path, owner_role):
    """A Google account belongs to ONE account server-wide: it cannot accept an invitation for another one (one generic
    409, no hint which account holds it), nothing is consumed, and without the claim it signs in to its one owner."""
    w = build(tmp_path)
    uid, tok = invite(w)
    gina = w.repos.accounts.create("gina", role=owner_role, status="active", now=1, google_link=GoogleLink(
        id="l" * 32, account_id="", uid="g-gina", via="signup", linked_ts=1))
    c = claimed_client(w, tok)
    r = google_login(c)
    assert r.status_code == 409 and r.json == {"error": "google_already_linked"}
    assert "gina" not in r.get_data(as_text=True) and "csrf_token" not in r.json
    assert cookie_header(r)                                                    # cleared
    assert w.repos.accounts.get(uid).status == "invited" and not w.repos.accounts.get(uid).google_linked
    assert claim(w.app.test_client(), tok).status_code == 200                  # the invitation is still usable
    r = google_login(w.app.test_client())                                     # no claim: the uid's one owner
    assert r.status_code == 200 and r.json["account"]["id"] == gina.id


def test_conflict_during_activation_restores_the_token_and_answers_generically(tmp_path, monkeypatch):
    w = build(tmp_path)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    real = w.repos.accounts.activate_invited

    def boom(*a, **k):
        raise Conflict("external id taken")
    monkeypatch.setattr(w.repos.accounts, "activate_invited", boom)
    r = google_login(c)
    assert r.status_code == 401 and r.json == {"error": "invalid credentials"}
    monkeypatch.setattr(w.repos.accounts, "activate_invited", real)
    assert w.repos.accounts.get(uid).status == "invited"
    assert claim(w.app.test_client(), tok).status_code == 200                  # token restored


def test_two_concurrent_logins_with_one_claim_have_exactly_one_winner(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    w.claims["tok-a"] = {"user_id": "g-a", **GOOGLE}
    w.claims["tok-b"] = {"user_id": "g-b", "email": "bob@gmail.com", "email_verified": True}
    value = cookie_header(claim(w.app.test_client(), tok))[0].split(";")[0].split("=", 1)[1]
    out, barrier = [], threading.Barrier(2)

    def go(t):
        c = w.app.test_client()
        c.set_cookie(COOKIE, value)
        barrier.wait()
        out.append(google_login(c, t))
    ts = [threading.Thread(target=go, args=(t,)) for t in ("tok-a", "tok-b")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    codes = sorted(r.status_code for r in out)
    assert codes == [200, 403], codes
    loser = [r for r in out if r.status_code == 403][0]
    assert loser.json["error"] == "invitation_expired"
    assert [x.uid for x in w.repos.google_links.list_for_account(uid)] in (["g-a"], ["g-b"])


def test_no_claim_no_match_closed_signup_names_masked_google_address(tmp_path):
    w = build(tmp_path)
    invite(w)
    w.claims["tok-gina"] = {"user_id": "g-x", "email": "gabriela@gmail.com", "email_verified": True}
    r = google_login(w.app.test_client())
    assert r.status_code == 403
    assert r.json == {"error": "signup_disabled", "google_email": "ga***@gmail.com"}
    assert "gabriela" not in r.get_data(as_text=True)
    assert w.repos.accounts.count() == 2                                         # admin + invited: nothing created
    w.claims["tok-gina"] = {"user_id": "g-x"}                                    # no email in the token
    assert google_login(w.app.test_client()).json == {"error": "signup_disabled"}


def test_email_equal_path_and_unverified_still_work_without_a_claim(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    w.claims["tok-gina"] = {"user_id": "g-i", "email": "IVY@example.com", "email_verified": False}
    assert google_login(w.app.test_client()).status_code == 403
    w.claims["tok-gina"] = {"user_id": "g-i", "email": "IVY@example.com", "email_verified": True}
    r = google_login(w.app.test_client())
    assert r.status_code == 200 and w.repos.accounts.by_google_uid("g-i").id == uid


def test_claim_does_not_open_signup_for_anyone_else(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    w.claims["tok-gina"] = {"user_id": "g-gina"}                       # unverified (no email): refused
    assert google_login(c).json["error"] == "google_email_unverified"
    # an anonymous second browser without the cookie is still refused
    w.claims["tok-gina"] = {"user_id": "g-z", **GOOGLE}
    assert google_login(w.app.test_client()).json["error"] == "signup_disabled"
    assert w.repos.accounts.get(uid).status == "invited"


def test_setup_required_gate_still_applies(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock, settings={"firebase_project_id": "p", "identity_provider": "firebase"},
                       firebase_verifier=lambda t, r, audience: {"aud": audience, "user_id": "u", **GOOGLE})
    c = app.test_client()
    r = google_login(c)
    assert r.status_code == 409 and r.json["error"] == "setup_required"
    assert c.post("/api/v1/auth/invite/claim", json={"token": "A" * 43}).status_code == 409


# ---------------- notification and audit ----------------
def test_claim_notification_and_audit_carry_only_masked_addresses(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    before = len(w.fm.to("ivy@example.com"))
    assert google_login(claimed_client(w, tok)).status_code == 200
    w.deliver()
    mails = w.fm.to("ivy@example.com")[before:]
    assert len(mails) == 1 and "invitation was accepted" in mails[0]["subject"].lower()
    body = mails[0]["text"]
    assert "gi***@gmail.com" in body and "gina@gmail.com" not in body and tok not in body
    assert "administrator" in body.lower()
    rows = w.ns.services.audit.list()
    e = [x for x in rows if x["action"] == "user.invite.accept"]
    assert len(e) == 1 and e[0]["target_id"] == uid
    assert "via=google_claim" in e[0]["detail"] and "gi***@gmail.com" in e[0]["detail"]
    blob = json.dumps(e)
    assert tok not in blob and "gina@gmail.com" not in blob and "ivy@example.com" not in blob


def test_admin_users_lists_the_account_as_a_google_user(tmp_path):
    w = build(tmp_path)
    uid, tok = invite(w)
    google_login(claimed_client(w, tok))
    users = w.admin.get("/api/v1/admin/users").json["users"]
    me = [u for u in users if u["id"] == uid][0]
    assert me["type"] == "cloud"


# ---------------- pages ----------------
def enable_google(w):
    r = w.admin.put("/api/v1/admin/auth", headers=w.csrf,
                    json={"firebase_enabled": True, "project_id": "p-proj1", "web_config": CFG})
    assert r.status_code == 200


def test_invite_page_google_button_only_when_ready_and_page_stays_strict(tmp_path):
    w = build(tmp_path)
    _, tok = invite(w)
    anon = w.app.test_client()
    html = anon.get(f"/invite/{tok}").get_data(as_text=True)
    assert 'id="invite-google"' not in html
    enable_google(w)
    r = anon.get(f"/invite/{tok}")
    html = r.get_data(as_text=True)
    assert 'id="invite-google"' in html and "ANY Google account" in html
    assert 'type="password"' in html                                          # password option remains
    assert "vendor/firebase" not in html and "gstatic" not in html and "inviteclaim.js" in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>|<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", html, re.I)
    assert r.headers["Content-Security-Policy"] == ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                                    "img-src 'self' data:; frame-ancestors 'none'")


def test_login_csp_unchanged_with_a_claim(tmp_path):
    w = build(tmp_path)
    enable_google(w)
    _, tok = invite(w)
    c = claimed_client(w, tok)
    csp = c.get("/login").headers["Content-Security-Policy"]
    plain = w.app.test_client().get("/login").headers["Content-Security-Policy"]
    assert csp == plain and "script-src 'self';" in csp and "apis.google.com" not in csp


def test_login_banner_only_with_a_valid_cookie_and_is_escaped(tmp_path):
    w = build(tmp_path)
    enable_google(w)
    uid, tok = invite(w, "ivy", "ph.x@example.com")
    assert "invite-claim-banner" not in w.app.test_client().get("/login").get_data(as_text=True)
    c = claimed_client(w, tok)
    r = c.get("/login")
    html = r.get_data(as_text=True)
    assert 'id="invite-claim-banner"' in html and "Accepting the invitation for" in html
    assert "ph***@example.com" in html and "ph.x@example.com" not in html and tok not in html
    assert 'id="claim-cancel"' in html and not cookie_header(r)
    # bad cookie: no banner, cookie cleared
    bad = w.app.test_client()
    bad.set_cookie(COOKIE, "garbage")
    r = bad.get("/login")
    assert "invite-claim-banner" not in r.get_data(as_text=True) and cookie_header(r)
    # no longer invited -> no banner, cleared
    w.repos.accounts.set_status(uid, "disabled")
    r = c.get("/login")
    assert "invite-claim-banner" not in r.get_data(as_text=True) and cookie_header(r)


def test_login_banner_text_is_html_escaped(tmp_path):
    from smsgw.mail import mask_email
    w = build(tmp_path)
    enable_google(w)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    hostile = "&'xyz@example.com"                           # first two characters are HTML-significant, mask_email allows them
    assert mask_email(hostile) == "&'***@example.com"
    w.repos.accounts.set_email(uid, hostile, verified=False)                 # hostile stored value (not reachable via the API)
    html = c.get("/login").get_data(as_text=True)
    assert 'id="invite-claim-banner"' in html                                # the banner IS rendered
    assert "&amp;&#39;***@example.com" in html                               # escaped forms
    assert "&'***" not in html and "&'" not in html.split('id="invite-claim-banner"', 1)[1].split("</div>", 1)[0]


def test_login_banner_absent_but_no_500_for_an_address_that_cannot_be_masked(tmp_path):
    from smsgw.mail import mask_email
    w = build(tmp_path)
    enable_google(w)
    uid, tok = invite(w)
    c = claimed_client(w, tok)
    w.repos.accounts.set_email(uid, "<b>x</b>@example.com", verified=False)
    assert mask_email("<b>x</b>@example.com") is None
    r = c.get("/login")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "invite-claim-banner" not in html and "<b>x</b>" not in html
    assert cookie_header(r)                                                  # the unusable claim is cleared


def test_login_page_without_google_ignores_a_claim(tmp_path):
    w = build(tmp_path)
    _, tok = invite(w)
    c = claimed_client(w, tok)
    r = c.get("/login")
    assert "invite-claim-banner" not in r.get_data(as_text=True)


def test_csp_of_invite_and_login_equal_the_previous_values(tmp_path):
    w = build(tmp_path)
    _, tok = invite(w)
    strict = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
    anon = w.app.test_client()
    assert anon.get(f"/invite/{tok}").headers["Content-Security-Policy"] == strict
    assert anon.get("/login").headers["Content-Security-Policy"] == strict
    enable_google(w)
    assert anon.get(f"/invite/{tok}").headers["Content-Security-Policy"] == strict
    cfg = anon.get("/login").headers["Content-Security-Policy"]
    assert cfg == ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                   "connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com "
                   "https://www.googleapis.com; frame-src https://p-proj1.firebaseapp.com https://accounts.google.com; "
                   "frame-ancestors 'none'")


# ---------------- M1: __Host- cookie name ----------------
def test_claim_cookie_name_rule_both_variants(tmp_path):
    from smsgw.inviteclaim import cookie_name
    assert cookie_name(True) == "__Host-smsgw_invite_claim" and cookie_name(False) == "smsgw_invite_claim"
    w = build(tmp_path)                                                       # https
    _, tok = invite(w)
    r = claim(w.app.test_client(), tok)
    assert not cookie_header(r, COOKIE_HTTP)
    h = cookie_header(r)[0]
    flags = [x.strip().lower() for x in h.split(";")[1:]]
    assert "secure" in flags and "path=/" in flags and "httponly" in flags
    assert not any(f.startswith("domain") for f in flags)                      # required by the __Host- prefix
    (tmp_path / "http").mkdir()
    w2 = build(tmp_path / "http", https=False)
    _, tok2 = invite(w2)
    r2 = claim(w2.app.test_client(), tok2)
    assert not cookie_header(r2) and cookie_header(r2, COOKIE_HTTP)
    assert not any(x.strip().lower().startswith("domain") for x in cookie_header(r2, COOKIE_HTTP)[0].split(";"))


def test_http_named_cookie_is_ignored_when_public_url_is_https(tmp_path):
    w = build(tmp_path)                                                       # https
    enable_google(w)
    uid, tok = invite(w)
    value = cookie_header(claim(w.app.test_client(), tok))[0].split(";")[0].split("=", 1)[1]
    planted = w.app.test_client()
    planted.set_cookie(COOKIE_HTTP, value)                                    # a sibling vhost / downgrade plants the plain name
    assert "invite-claim-banner" not in planted.get("/login").get_data(as_text=True)
    r = google_login(planted)
    assert r.status_code in (401, 403) and w.repos.accounts.get(uid).status == "invited"
    assert not w.repos.accounts.get(uid).google_linked
    ok = w.app.test_client()                                                  # the prefixed name does work
    ok.set_cookie(COOKIE, value)
    assert "invite-claim-banner" in ok.get("/login").get_data(as_text=True)


def test_clear_endpoint_uses_the_deployment_cookie_name(tmp_path):
    for https, name in ((True, COOKIE), (False, COOKIE_HTTP)):
        (tmp_path / str(https)).mkdir()
        w = build(tmp_path / str(https), https=https)
        r = w.app.test_client().delete("/api/v1/auth/invite/claim")
        assert r.status_code == 200 and cookie_header(r, name) and not cookie_header(r, COOKIE if not https else COOKIE_HTTP)


# ---------------- M2: conditional unconsume ----------------
def _resend_then_conflict(w, uid, monkeypatch):
    def boom(*a, **k):
        w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf)   # lands between consume and the failure
        raise Conflict("external id taken")
    monkeypatch.setattr(w.repos.accounts, "activate_invited", boom)


def test_conflict_after_a_resend_does_not_revive_the_old_token(tmp_path, monkeypatch):
    w = build(tmp_path)
    uid, tok = invite(w)
    old = w.repos.account_tokens.live_by_hash(__import__("hashlib").sha256(tok.encode()).hexdigest(), ("invite",), 0)
    c = claimed_client(w, tok)
    _resend_then_conflict(w, uid, monkeypatch)
    r = google_login(c)
    assert r.status_code == 401 and r.json == {"error": "invalid credentials"}
    assert w.repos.account_tokens.live_by_id(old.id, "invite", 0) is None       # old stays dead
    assert claim(w.app.test_client(), tok).status_code == 400
    w.deliver()                                                                 # exactly one live token: the resent one
    live = [m for m in w.fm.to("ivy@example.com") if LINK.search(m["text"])]
    newtok = LINK.search(live[-1]["text"]).group(1)
    assert newtok != tok and claim(w.app.test_client(), newtok).status_code == 200


# ---------------- M5: the acceptance doc quotes the banner exactly ----------------
def test_acceptance_doc_banner_text_equals_the_rendered_banner(tmp_path):
    import html as _html
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[2] / "docs" / "acceptance-phase1.md").read_text()
    m = re.search(r'A banner reads "(Accepting the invitation for [^"]+)"', doc)
    assert m, "the acceptance doc no longer quotes the banner"
    w = build(tmp_path)
    enable_google(w)
    _, tok = invite(w)                                                          # ivy@example.com -> i***@example.com
    page = claimed_client(w, tok).get("/login").get_data(as_text=True)
    p = re.search(r'<div id="invite-claim-banner"[^>]*>\s*<p>(.*?)</p>', page, re.S).group(1)
    rendered = " ".join(_html.unescape(re.sub(r"<[^>]+>", "", p)).split())
    assert m.group(1) == rendered, (m.group(1), rendered)


# ---------------- Task 39: the acceptance doc quotes the closed-signup message exactly ----------------
def _closed_signup_quote(doc):
    m = re.search(r'"You signed in as g\*\*\*@gmail\.com\. (Signups are closed[^"]+)"', doc)
    return m.group(1) if m else None


def test_acceptance_doc_closed_signup_text_equals_the_login_message():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    doc = (root / "docs" / "acceptance-phase1.md").read_text()
    js = (root / "server" / "smsgw" / "web" / "static" / "googlelogin.js").read_text()
    quoted = _closed_signup_quote(doc)
    assert quoted, "the acceptance doc no longer quotes the closed-signup message"
    real = re.search(r'signup_disabled: "([^"]+)"', js).group(1)
    assert quoted == real, (quoted, real)
    assert "Continue with Google" not in doc          # the button's visible word is "Google"
