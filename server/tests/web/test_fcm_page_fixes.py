"""Task 26 part A: page structure/wording fixes on /admin/fcm and the guide (behaviour lives in the node tests)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"


def _page(env):
    return env[1].get("/admin/fcm").get_data(as_text=True)


def test_step1_wording_matches_the_file_loads_at_once_behaviour(env):
    html = _page(env)
    assert "choose the file below &mdash; it loads at once &mdash; or paste its contents and press the <strong>upload button</strong> (an arrow into a tray) beside the paste box" in html
    assert "and press <em>Load from google-services.json</em>" not in html


def test_route_b_wording(env):
    html = _page(env)
    assert "the other one, if you see two" not in html
    assert "any account whose email does not start <code>firebase-adminsdk-</code> is not the right one" in html


def test_reset_is_per_file_with_an_in_page_confirmation(env):
    html = _page(env)
    assert 'id="fcm-remove"' not in html and "Remove Firebase configuration" not in html
    assert 'id="reset-card"' not in html and 'name="reset-choice"' not in html          # the keep/clear radios are gone
    assert "Keep client options" not in html and "Also clear client options" not in html
    for p in ("sa", "opts"):
        for part in ("open", "panel", "ack", "confirm", "cancel", "title", "deletes", "consequence"):
            assert f'id="{p}-reset-{part}"' in html, (p, part)
    assert html.count('type="checkbox" id="sa-reset-ack"') == 1
    assert 'id="project-warning"' in html


def test_no_inline_styles_or_scripts_on_the_fcm_page(env):
    html = _page(env)
    assert " style=" not in html and not re.search(r"<script(?![^>]*\bsrc=)", html)


def test_admin_fcm_js_has_no_chained_confirm_dialogs():
    js = (STATIC / "admin_fcm.js").read_text()
    assert not re.search(r"window\.confirm|(?<![\w.])confirm\(", js) and "fcm-remove" not in js and "reset-choice" not in js
    assert "G.TOO_LARGE_MESSAGE" in js and 'repeat(' not in js


def test_guide_describes_reset_correctly(env):
    g = env[1].get("/admin/firebase-guide").get_data(as_text=True)
    assert "(service account only)" not in g and "Remove Firebase configuration" not in g
    assert "FCM_SERVICE_ACCOUNT" in g


def test_docs_self_hosting_states_file_source_is_read_only_and_never_shadowed():
    sh = (Path(__file__).resolve().parents[3] / "docs" / "self-hosting.md").read_text()
    assert "an uploaded key takes precedence" not in sh
    assert "read-only in the UI" in sh and "file_sourced" in sh and "can never shadow the file" in sh
