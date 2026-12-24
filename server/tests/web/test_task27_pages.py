"""Task 27 page structure: view + Reset on /admin/fcm, the status hub, tabs, chips, the Authentication page fix."""
import re
from pathlib import Path

from test_pages import _assert_clean

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "templates"


def _get(env, path):
    r = env[1].get(path)
    assert r.status_code == 200, path
    _assert_clean(r)
    return r.get_data(as_text=True)


def test_fcm_page_has_views_and_no_window_confirm(env):
    html = _get(env, "/admin/fcm")
    for i in ("opts-edit", "opts-view", "ov-projectId", "ov-applicationId", "ov-gcmSenderId", "ov-apiKey", "sa-howto",
              "sa-edit", "sa-done"):
        assert f'id="{i}"' in html, i
    # the loader and the inputs live ONLY inside the part that is hidden once all four values are saved
    edit = html[html.index('id="opts-edit"'):html.index('id="opts-view"')]
    assert 'id="gs-file"' in edit and 'id="opts-form"' in edit and "Load from google-services.json" in edit
    view = html[html.index('id="opts-view"'):html.index('id="step1-done"')]
    assert not re.findall(r'<input(?![^>]*type="checkbox")', view) and "<textarea" not in view     # only the "I understand" tick
    assert "Reset client options" in html and "Reset service-account key" in html
    assert "(<em>Reset client options</em>), confirm" in html and "trash-can button" in html            # (e) changing a value = Reset, then add again
    js = (STATIC / "admin_fcm.js").read_text() + (STATIC / "fcmlogic.js").read_text()
    assert not re.search(r"window\.confirm|(?<![\w.])confirm\(", js)


def test_service_account_summary_only_inside_the_hidden_done_block(env):
    html = _get(env, "/admin/fcm")
    done = html[html.index('id="sa-done"'):html.index('id="sa-status"')]
    assert "sa-summary" in done and "sa-reset-open" in done          # Re-initialise now lives in step 3 (Verify)
    assert "sa-text" not in done and 'type="file"' not in done and 'type="submit"' not in done


def test_confirm_button_starts_disabled_and_panel_hidden(env):
    html = _get(env, "/admin/fcm")
    for p in ("sa", "opts"):
        assert re.search(rf'id="{p}-reset-panel"[^>]*tabindex="-1"[^>]*hidden', html)
        assert re.search(rf'id="{p}-reset-confirm"[^>]*disabled', html)


def test_hub_has_summary_cards_container_legend_and_audit_is_not_a_status_card(env):
    html = _get(env, "/admin/settings")
    assert 'id="setup-cards"' in html and 'id="setup-summary"' in html
    for word in ("Complete", "Needs setup", "Optional"):
        assert word in html
    audit = html[html.index("<h2>Audit log</h2>"):]
    assert "data-setup-id" not in audit and "Not a setup item" in audit


def test_tabs_and_users_chips_use_the_shared_indicator(env):
    for path in ("/admin/fcm", "/admin/auth", "/admin/email", "/admin/settings", "/admin/audit"):
        html = _get(env, path)
        tabs = html[html.index('<nav class="tabs"'):html.index("</nav>", html.index('<nav class="tabs"'))]
        assert tabs.count('class="setup-icon"') == 3, path
        for sid in ("push", "authentication", "email"):
            assert f'data-setup-id="{sid}"' in tabs, (path, sid)
    users = _get(env, "/admin/users")
    for sid in ("push", "authentication", "email"):
        assert f'data-setup-id="{sid}"' in users
    assert users.count('class="setup-icon"') == 3
    assert "setupstatus.js" in users and "setup_indicators.js" in users


def test_indicator_scripts_only_for_admins(env, user_client):
    uc, _ = user_client
    assert "setup_indicators.js" not in uc.get("/").get_data(as_text=True)
    assert "setup_indicators.js" in env[1].get("/admin/users").get_data(as_text=True)


def test_email_page_wording(env):
    html = _get(env, "/admin/email")
    assert ("<strong>Required</strong> &mdash; needed to email invitations, verification links and two-factor recovery. Without it an "
            "admin must copy invitation links by hand (stopgap) and email recovery is unavailable.") in html


def test_css_defines_setup_classes_and_tokens_for_both_schemes():
    css = (STATIC / "app.css").read_text()
    for cls in (".setup-card.is-complete", ".setup-card.is-todo", ".setup-card.is-optional"):
        assert cls in css
    assert css.count("--setup-ok:") == 3 and css.count("--setup-bad:") == 3 and css.count("--setup-opt:") == 3   # light + dark (media query) + dark (data-theme), Task 33


def _lum(hexcol):
    c = [int(hexcol[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_setup_colours_meet_wcag_aa_on_the_card_background():
    css = (STATIC / "app.css").read_text()
    root = css[css.index(":root, :root[data-theme=\"light\"] {"):css.index("@media (prefers-color-scheme: dark)")]   # Task 33: token blocks restructured
    dark = css[css.index("@media (prefers-color-scheme: dark)"):css.index("* { box-sizing")]
    for scheme in (root, dark):
        card = re.search(r"--card: (#[0-9a-f]{6})", scheme).group(1)
        for tok in ("--setup-ok", "--setup-bad", "--setup-opt"):
            col = re.search(rf"{tok}: (#[0-9a-f]{{6}})", scheme).group(1)
            assert _ratio(col, card) >= 4.5, (tok, col, card, _ratio(col, card))
        fg, bg = re.search(r"--danger-fg: (#[0-9a-f]{6})", scheme).group(1), re.search(r"--danger: (#[0-9a-f]{6})", scheme).group(1)
        assert _ratio(fg, bg) >= 4.5, ("danger button", fg, bg)


# ---- Authentication page: the push banner must not be mistaken for the 'SDK not vendored' notice ----
def test_auth_page_marks_the_missing_bundle_with_its_own_id_only_when_missing(env, monkeypatch):
    html = _get(env, "/admin/auth")
    assert 'id="sdk-missing"' not in html                       # bundle is vendored in the repo
    from smsgw.api import web
    monkeypatch.setattr(web, "firebase_sdk_available", lambda *a, **k: False)
    html = env[1].get("/admin/auth").get_data(as_text=True)
    assert 'id="sdk-missing"' in html and "not vendored" in html


def test_auth_page_with_unconfigured_push_still_has_the_banner_but_no_sdk_marker(tmp_path, clock):
    from test_tokens_and_fcm import _no_file_env
    app, c, csrf = _no_file_env(tmp_path, clock)
    html = c.get("/admin/auth").get_data(as_text=True)
    assert 'id="push-banner"' in html and 'class="banner"' in html     # the generic banner is on the page
    assert 'id="sdk-missing"' not in html                              # ... and says nothing about the SDK


def test_admin_auth_js_no_longer_guesses_from_any_banner():
    js = (STATIC / "admin_auth.js").read_text()
    assert '".banner"' not in js and "querySelector(\".banner\")" not in js
    assert 'byId("sdk-missing")' in js


def test_step5_and_self_hosting_say_login_contacts_google_on_every_load():
    root = Path(__file__).resolve().parents[3]
    doc = (root / "docs" / "self-hosting.md").read_text()
    assert "every visit to `/login` contacts Google on page load" in doc
    page = (TEMPLATES / "admin_auth.html").read_text()
    assert "Google is contacted on every visit to <code>/login</code>" in page and "one CSP error in the console per load" in page


def test_guide_and_docs_use_the_right_api_key_error_name():
    root = Path(__file__).resolve().parents[3]
    guide = (TEMPLATES / "firebase_guide.html").read_text()
    assert "auth/api-key-not-valid" in guide and "raises it only for an empty key" in guide
    assert "<code>auth/invalid-api-key</code></td><td>The <code>apiKey</code> saved in Authentication settings is wrong" not in guide
    acc = (root / "docs" / "acceptance-phase1.md").read_text()
    assert "`auth/api-key-not-valid.please-pass-a-valid-api-key.`" in acc
    assert "fails with `auth/invalid-api-key` (this is the" not in acc


def test_vendor_check_also_verifies_license_and_version():
    script = (Path(__file__).resolve().parents[2] / "tools" / "vendor_firebase.sh").read_text()
    assert "cmp -s" in script and "firebase.LICENSE" in script and "VERSION" in script
    assert script.index("cmp -s") < script.index('mkdir -p "$out"')       # compared in --check, before anything is written


def test_api_docs_describe_the_new_contract():
    doc = (Path(__file__).resolve().parents[3] / "docs" / "api.md").read_text()
    for needle in ("409 already_configured", "422 confirmation_required", "settings.fcm.reset", "settings.fcm.client_options.reset",
                   "GET /api/v1/admin/setup-status", "DELETE /api/v1/admin/fcm/client-options", '{"confirm":"reset"}',
                   "keep_client_options"):
        assert needle in doc or needle == "keep_client_options", needle
    assert "keep_client_options" not in doc


def test_acceptance_doc_has_the_task27_walkthrough():
    doc = (Path(__file__).resolve().parents[3] / "docs" / "acceptance-phase1.md").read_text()
    for needle in ("(Task 27)", "RED border, cross, \"Needs setup\"", "BLUE border, diamond, \"Optional\"", "GREEN border, tick",
                   "I understand", "409 {\"error\":\"already_configured\"", "422 confirmation_required", "prefers-color-scheme",
                   "Escape", "sdk-missing"):
        assert needle in doc, needle
