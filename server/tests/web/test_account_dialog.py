"""The header's "Your account" dialog (spec 2026-12-26-google-account-linking-design.md §7.1) and the password-reset page:
markup, accessibility hooks, what each kind of account sees, and the shared JS modules."""
import re
from pathlib import Path

from e2e_helpers import google_link, user_session
from smsgw.mail import FakeMailer

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>|<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", re.I)


def _dialog(html):
    m = re.search(r'<dialog id="account-dialog".*?</dialog>', html, re.S)
    return m.group(0) if m else None


def _tag(html, ident):
    m = re.search(rf'<(?:button|a)\b[^>]*\bid="{ident}"[^>]*>', html)
    return m.group(0) if m else None


def test_user_page_has_the_header_button_and_the_modal(env, user_client):
    uc, _ = user_client
    r = uc.get("/devices")
    html = r.get_data(as_text=True)
    btn = _tag(html, "account-open")
    assert btn and btn.startswith("<button") and 'aria-haspopup="dialog"' in btn and 'aria-controls="account-dialog"' in btn
    assert 'aria-label="Your account: normal"' in btn and "who-name" in btn
    assert re.search(r'id="account-open".*?<use href="#i-user"/></svg><span class="btn-text">normal</span>', html, re.S)
    d = _dialog(html)
    assert d and 'aria-modal="true"' in d and 'aria-labelledby="acct-title"' in d and 'id="acct-title"' in d
    assert 'data-role="user"' in d and 'data-manage="1"' in d
    for ident in ("acct-close", "acct-back", "acct-open-password", "acct-open-email", "acct-open-2fa", "acct-password",
                  "acct-email-form", "acct-2fa", "acct-2fa-disable", "acct-codes-done"):
        assert f'id="{ident}"' in d, ident
    assert '<dd id="acct-username" data-value="normal">normal</dd>' in d and "<dd>User</dd>" in d and ">Password<" in d
    assert 'name="confirm"' in d                                           # new password asked twice
    for js in ("accountmodel.js", "totpflow.js", "accountdialog.js"):
        assert f"/static/{js}" in html, js
    assert r.headers["Content-Security-Policy"] == CSP and not INLINE.search(html)


def test_admin_page_has_the_dialog_with_the_administrator_role(env):
    _, admin, _ = env
    html = admin.get("/admin/users").get_data(as_text=True)
    d = _dialog(html)
    assert d and 'data-role="admin"' in d and "<dd>Administrator</dd>" in d and 'id="acct-email-hint"' in d


def test_security_page_links_to_itself_and_has_no_dialog(env, user_client):
    uc, _ = user_client
    html = uc.get("/account/security").get_data(as_text=True)
    link = _tag(html, "account-open")
    assert link and link.startswith("<a") and 'aria-current="page"' in link and 'href="/account/security"' in link
    assert _dialog(html) is None and "accountdialog.js" not in html
    assert 'name="confirm_password"' in html                                # the full page asks twice as well
    for js in ("accountmodel.js", "totpflow.js", "security.js"):
        assert f"/static/{js}" in html, js


def test_google_only_account_sees_facts_but_no_password_rows(env):
    app, _, _ = env
    repos = app.extensions["smsgw"].repos
    acct = repos.accounts.create("gina", role="user", status="active", google_link=google_link("uid-gina"), now=1000,
                                 email="gina@example.com", email_verified=True)
    c = app.test_client()
    with c.session_transaction() as s:
        s["account_id"], s["epoch"], s["csrf"] = acct.id, acct.session_epoch, "x" * 43
    html = c.get("/devices").get_data(as_text=True)
    d = _dialog(html)
    assert d and 'data-manage="1"' not in d and ">Google<" in d and "gina@example.com (verified)" in d
    for ident in ("acct-password", "acct-email-form", "acct-2fa", "acct-open-password", "acct-open-2fa"):
        assert f'id="{ident}"' not in d, ident
    assert "there is no password to change here" in d


def test_two_factor_state_is_rendered(env, user_client):
    uc, csrf = user_client
    from smsgw import totp
    app = env[0]
    clock = app.extensions["smsgw"].services.twofactor._now
    secret = uc.post("/api/v1/account/totp/begin", headers=csrf).json["secret"]
    assert uc.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": totp.code_at(secret, clock())}).status_code == 200
    d = _dialog(uc.get("/devices").get_data(as_text=True))
    assert '<dd id="acct-2fa-state">on</dd>' in d


def test_public_pages_have_no_dialog(env):
    c = env[0].test_client()
    for path in ("/login", "/signup", "/password-reset/" + "A" * 43):
        html = c.get(path).get_data(as_text=True)
        assert _dialog(html) is None and 'id="account-open"' not in html, path


def test_password_reset_page(env):
    r = env[0].test_client().get("/password-reset/" + "A" * 43)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'data-page="password-reset"' in html and f'data-token="{"A" * 43}"' in html
    assert 'name="new_password"' in html and 'name="confirm_password"' in html and 'id="reset-code" hidden' in html
    assert "/static/accountmodel.js" in html and "/static/password_reset.js" in html
    assert r.headers["Content-Security-Policy"] == CSP and r.headers["Referrer-Policy"] == "no-referrer"
    assert not INLINE.search(html)


def test_login_page_forgot_panel_without_smtp_is_absent(env):
    html = env[0].test_client().get("/login").get_data(as_text=True)
    assert 'id="forgot-link"' not in html                                  # the env fixture has no mailer


def test_dialog_script_uses_no_browser_dialogs_and_restores_focus():
    js = (STATIC / "accountdialog.js").read_text()
    assert not re.search(r"(?<![\w.])(?:window\.)?(?:alert|confirm|prompt)\(", js)        # no browser dialog boxes
    assert "window.confirm" not in js and "innerHTML" not in js and "insertAdjacentHTML" not in js
    assert "showModal" in js and '"cancel"' in js and '"close"' in js and "opener.focus()" in js
    assert 'ev.key !== "Tab"' in js                                       # focus is kept inside
    assert "SGTotpFlow.create" in js and "SGAccount" in js
    sec = (STATIC / "security.js").read_text()
    assert "SGTotpFlow.create" in sec and "/api/v1/account/totp/begin" not in sec   # one copy of the two-factor flow
    for f in ("password_reset.js", "login.js", "totpflow.js", "accountmodel.js"):
        t = (STATIC / f).read_text()
        assert "innerHTML" not in t and "window.confirm" not in t and not re.search(r"(?<![\w.])alert\(", t), f


def test_admin_user_detail_offers_the_edit_button_only_on_the_own_record(env, user_client):
    app, c, _ = env
    repos = app.extensions["smsgw"].repos
    own, other = repos.accounts.by_username("boss"), repos.accounts.by_username("normal")
    mine = c.get(f"/admin/users/{own.id}").get_data(as_text=True)
    theirs = c.get(f"/admin/users/{other.id}").get_data(as_text=True)
    assert 'id="acct-open-here"' in mine and 'id="own-account"' in mine
    assert 'id="acct-open-here"' not in theirs


def test_admin_user_detail_has_the_edit_details_card_for_other_accounts(env, user_client):
    app, c, _ = env
    repos = app.extensions["smsgw"].repos
    other = repos.accounts.by_username("normal")
    admin2 = repos.accounts.create("boss2", role="admin", status="active", now=1000)
    own = repos.accounts.by_username("boss")
    for target in (other, admin2):                                         # other administrators too (owner ruling)
        r = c.get(f"/admin/users/{target.id}")
        html = r.get_data(as_text=True)
        card = re.search(r'<section class="card" id="edit-details".*?</section>', html, re.S).group(0)
        for ident in ("ue-profile", "ue-profile-save", "ue-open-password", "ue-password", "ue-password-save",
                      "ue-totp-reset-open", "ue-totp-reset-panel", "ue-totp-reset-confirm", "ue-google-list",
                      "ue-google-reset-panel", "ue-google-reset-confirm"):
            assert f'id="{ident}"' in card, ident
        for name in ('name="display_name"', 'name="username"', 'name="email"', 'name="next"', 'name="confirm"'):
            assert name in card, name
        assert "the current address stays until it is confirmed" in card
        assert 'id="own-account"' not in html
        assert r.headers["Content-Security-Policy"] == CSP and not INLINE.search(html)
    mine = c.get(f"/admin/users/{own.id}").get_data(as_text=True)
    assert 'id="edit-details"' not in mine and 'id="own-account"' in mine


def test_admin_user_detail_script_uses_in_page_confirmations():
    js = (STATIC / "admin_user_detail.js").read_text()
    edit = js[js.index("// ---------------- Edit details"):]
    assert "window.confirm" not in edit and "window.prompt" not in edit and "innerHTML" not in js
    for path in ('base + "/profile"', 'base + "/password"', 'base + "/totp"', 'base + "/google/"'):
        assert path in edit, path
    assert "pw.reset()" in edit                                             # typed passwords are cleared
    assert "u.display_name" in js and "textContent" in js


def test_dialog_has_the_name_panel_and_the_google_row(env, user_client):
    uc, csrf = user_client
    assert uc.put("/api/v1/account/profile", headers=csrf, json={"display_name": "<b>Norm</b>"}).status_code == 200
    d = _dialog(uc.get("/devices").get_data(as_text=True))
    assert 'id="acct-display-name" data-value="&lt;b&gt;Norm&lt;/b&gt;">&lt;b&gt;Norm&lt;/b&gt;</dd>' in d     # escaped text
    assert "<b>Norm</b>" not in d
    form = re.search(r'<form id="acct-profile".*?</form>', d, re.S).group(0)
    for name in ('name="display_name"', 'name="username"', 'name="password"', 'name="code"', 'id="acct-profile-save"'):
        assert name in form, name
    assert '<span class="btn-text">' not in form                            # icon-only save button
    assert _tag(d, "acct-open-profile") and 'href="/account/security#google-accounts"' in _tag(d, "acct-google-link")
    assert '<span id="acct-google-count">none linked</span>' in d
    assert "<strong>pencil</strong> display name and username" in d


def test_google_only_dialog_has_the_name_panel_without_a_password(env):
    app, _, _ = env
    repos = app.extensions["smsgw"].repos
    acct = repos.accounts.create("gina", role="user", status="active", google_link=google_link("uid-gina"), now=1000)
    c = app.test_client()
    with c.session_transaction() as s:
        s["account_id"], s["epoch"], s["csrf"] = acct.id, acct.session_epoch, "x" * 43
    d = _dialog(c.get("/devices").get_data(as_text=True))
    form = re.search(r'<form id="acct-profile".*?</form>', d, re.S).group(0)
    assert 'name="username"' in form and 'name="password"' not in form and 'name="code"' not in form
    assert _tag(d, "acct-open-profile") and '<span id="acct-google-count">1 linked</span>' in d


def test_dialog_script_wires_the_name_panel():
    js = (STATIC / "accountdialog.js").read_text()
    assert '"/api/v1/account/profile"' in js and "M.profileChange" in js and "textContent = d.display_name" in js
    assert js.index("acct-open-profile") < js.rindex("if (!manage) { return; }")       # also for Google-only accounts
