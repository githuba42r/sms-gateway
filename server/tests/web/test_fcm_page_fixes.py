"""Task 26 part A: page structure/wording fixes on /admin/fcm and the guide (behaviour lives in the node tests)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"


def _page(env):
    return env[1].get("/admin/fcm").get_data(as_text=True)


def test_step1_wording_matches_the_file_loads_at_once_behaviour(env):
    html = _page(env)
    assert "choose the file below &mdash; it loads at once &mdash; or paste its contents and press <em>Load</em>" in html
    assert "and press <em>Load from google-services.json</em>" not in html


def test_route_b_wording(env):
    html = _page(env)
    assert "the other one, if you see two" not in html
    assert "any account whose email does not start <code>firebase-adminsdk-</code> is not the right one" in html


def test_reset_is_an_in_page_choice_and_the_duplicate_remove_button_is_gone(env):
    html = _page(env)
    assert 'id="fcm-remove"' not in html and "Remove Firebase configuration" not in html
    assert 'id="reset-panel"' in html and 'id="reset-cancel"' in html and 'id="reset-confirm"' in html
    radios = re.findall(r'<input type="radio" name="reset-choice" value="(keep|clear)"( checked)?>', html)
    assert [r[0] for r in radios] == ["keep", "clear"] and radios[0][1] and not radios[1][1]
    assert "Keep client options" in html and "Also clear client options" in html
    assert 'id="reset-status"' in html           # reports inline, not only in the top flash
    assert 'id="project-warning"' in html


def test_no_inline_styles_or_scripts_on_the_fcm_page(env):
    html = _page(env)
    assert " style=" not in html and not re.search(r"<script(?![^>]*\bsrc=)", html)


def test_admin_fcm_js_has_no_chained_confirm_dialogs():
    js = (STATIC / "admin_fcm.js").read_text()
    assert "confirm(" not in js and "sa-reset" not in js and "fcm-remove" not in js
    assert "G.TOO_LARGE_MESSAGE" in js and 'repeat(' not in js


def test_guide_describes_reset_correctly(env):
    g = env[1].get("/admin/firebase-guide").get_data(as_text=True)
    assert "(service account only)" not in g and "Remove Firebase configuration" not in g
    assert "also clear" in g and "FCM_SERVICE_ACCOUNT" in g


def test_docs_self_hosting_states_file_source_is_read_only_and_db_wins():
    sh = (Path(__file__).resolve().parents[3] / "docs" / "self-hosting.md").read_text()
    assert "an uploaded key takes precedence" not in sh
    assert "read-only in the UI" in sh and "key stored through the UI or API wins" in sh
