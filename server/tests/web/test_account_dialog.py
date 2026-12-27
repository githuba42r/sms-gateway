"""The header's account-settings window (the Account security page in a modal) and the password-reset page:
markup, accessibility hooks, what each kind of account sees, and the shared JS modules."""
import re
from pathlib import Path

from e2e_helpers import google_link, user_session
from smsgw.mail import FakeMailer

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>|<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", re.I)


def _dialog(html):
    m = re.search(r'<dialog id="settings-dialog".*?</dialog>', html, re.S)
    return m.group(0) if m else None


def _tag(html, ident):
    m = re.search(rf'<(?:button|a)\b[^>]*\bid="{ident}"[^>]*>', html)
    return m.group(0) if m else None


def test_security_page_links_to_itself_and_has_no_dialog(env, user_client):
    uc, _ = user_client
    html = uc.get("/account/security").get_data(as_text=True)
    link = _tag(html, "account-open")
    assert link and link.startswith("<a") and 'aria-current="page"' in link and 'href="/account/security"' in link
    assert _dialog(html) is None and "accountdialog.js" not in html
    assert 'name="confirm_password"' in html                                # the full page asks twice as well
    for js in ("accountmodel.js", "totpflow.js", "security.js"):
        assert f"/static/{js}" in html, js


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


def test_admin_user_detail_has_no_own_account_banner_and_marks_the_own_record(env, user_client):
    app, c, _ = env
    repos = app.extensions["smsgw"].repos
    own, other = repos.accounts.by_username("boss"), repos.accounts.by_username("normal")
    mine = c.get(f"/admin/users/{own.id}").get_data(as_text=True)
    theirs = c.get(f"/admin/users/{other.id}").get_data(as_text=True)
    for html in (mine, theirs):
        assert 'id="own-account"' not in html and 'id="acct-open-here"' not in html and "This is your own account" not in html
        assert 'id="devices-card"' in html and "pwstrength.js" in html
    assert 'id="edit-dialog"' in theirs and 'id="ue-google-list"' in theirs and 'id="ue-pw-box"' in theirs
    assert 'id="edit-dialog"' not in mine and 'id="ue-pw-box"' not in mine
    assert 'id="ue-open-settings"' in theirs and 'id="own-open-settings"' not in theirs
    assert 'id="own-open-settings"' in mine and 'id="ue-open-settings"' not in mine
    assert 'data-own="1"' in mine and 'data-own="1"' not in theirs


def test_admin_user_detail_has_the_account_settings_dialog_for_other_accounts(env, user_client):
    app, c, _ = env
    repos = app.extensions["smsgw"].repos
    other = repos.accounts.by_username("normal")
    admin2 = repos.accounts.create("boss2", role="admin", status="active", now=1000)
    own = repos.accounts.by_username("boss")
    for target in (other, admin2):                                         # other administrators too (owner ruling)
        r = c.get(f"/admin/users/{target.id}")
        html = r.get_data(as_text=True)
        dlg = re.search(r'<dialog id="edit-dialog".*?</dialog>', html, re.S).group(0)
        for ident in ("ue-methods", "ue-profile", "ue-name-card", "ue-email-card", "ue-password-card", "ue-pw-state", "ue-password",
                      "ue-password-save", "ue-pw-box", "ue-2fa-card", "ue-2fa-note", "ue-totp-reset-open", "ue-totp-reset-panel",
                      "ue-totp-reset-confirm", "u-google", "ue-google-list", "ue-google-note", "ue-google-reset-panel",
                      "ue-google-reset-confirm", "ue-profile-save", "ue-email-save", "ue-st-name", "ue-st-email",
                      "ue-st-password", "ue-st-2fa", "ue-st-google"):
            assert f'id="{ident}"' in dlg, ident
        for name in ('name="display_name"', 'name="username"', 'name="email"', 'name="new_password"', 'name="confirm_password"'):
            assert name in dlg, name
        assert "the current one stays until it is confirmed" in dlg
        assert 'id="own-account"' not in html
        assert "ue-pending" not in html and "approval" not in html.lower()                 # nothing is proposed any more
        assert r.headers["Content-Security-Policy"] == CSP and not INLINE.search(html)
    mine = c.get(f"/admin/users/{own.id}").get_data(as_text=True)
    assert 'id="edit-dialog"' not in mine


def test_admin_user_detail_script_uses_in_page_confirmations():
    js = (STATIC / "admin_user_detail.js").read_text()
    edit = js[js.index("// ---------------- Edit details"):]
    assert "window.confirm" not in edit and "window.prompt" not in edit and "innerHTML" not in js
    for path in ('base + "/profile"', 'base + "/password"', 'base + path', '"/totp"', '"/google/"'):
        assert path in edit, path
    assert "pw.reset()" in edit                                             # typed passwords are cleared
    assert "SGPwStrength.update" in edit and "SGSettingsModal.open" in js
    assert "/pending" not in js and "password-request" not in js and "approval" not in js
    assert "u.display_name" in js and "textContent" in js



def test_header_button_opens_the_settings_window(env, user_client):
    uc, _ = user_client
    r = uc.get("/devices")
    html = r.get_data(as_text=True)
    btn = _tag(html, "account-open")
    assert btn and btn.startswith("<button") and 'aria-haspopup="dialog"' in btn and 'aria-controls="settings-dialog"' in btn
    assert 'aria-label="Your account: normal"' in btn and "who-name" in btn
    d = _dialog(html)
    assert d and 'aria-modal="true"' in d and 'aria-labelledby="settings-title"' in d and 'id="settings-body"' in d
    assert 'id="settings-close"' in d
    for js in ("accountmodel.js", "pwstrength.js", "settingsmodal.js"):
        assert f"/static/{js}" in html, js
    assert "accountdialog.js" not in html and 'id="account-dialog"' not in html
    assert r.headers["Content-Security-Policy"] == CSP and not INLINE.search(html)


def test_settings_fragment_is_the_security_page_without_the_chrome(env, user_client):
    uc, _ = user_client
    frag = uc.get("/account/security?fragment=1").get_data(as_text=True)
    assert "<html" not in frag and 'id="profile-card"' in frag and 'id="signin-methods"' in frag
    assert 'id="fragment-scripts"' in frag and "security.js" in frag and "profilecard.js" in frag
    assert "<html" in uc.get("/account/security").get_data(as_text=True)


def test_settings_script_uses_no_browser_dialogs_and_keeps_the_recovery_codes():
    js = (STATIC / "settingsmodal.js").read_text()
    assert not re.search(r"(?<![\w.])(?:window\.)?(?:alert|confirm|prompt)\(", js) and "innerHTML" not in js
    assert "showModal" in js and '"cancel"' in js and "codes-box" in js
    for f in ("password_reset.js", "login.js", "totpflow.js", "accountmodel.js", "profilecard.js", "approve.js"):
        t = (STATIC / f).read_text()
        assert "innerHTML" not in t and "window.confirm" not in t and not re.search(r"(?<![\w.])alert\(", t), f
