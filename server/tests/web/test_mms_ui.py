"""MMS W2/W3: the Conversations page carries the attach controls, chips region, drop overlay and lightbox; the scripts are DOM
glue over node-tested models, CSP-safe (no inline code, no blob: previews, no innerHTML)."""
import re
from pathlib import Path

from test_icon_lint import lint_html

STATIC = Path(__file__).resolve().parents[2] / "smsgw/web/static"


def page(user_client, path="/conversation/%2B61412345678"):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True), r


def test_attach_controls_and_regions_are_on_the_page(user_client):
    html, r = page(user_client)
    assert 'id="mms-attach"' in html and 'aria-label="Attach files (picture message)"' in html
    assert re.search(r'<input type="file" id="mms-file"[^>]*multiple[^>]*accept="image/\*,video/\*,audio/\*,\.vcf"', html)
    assert 'capture' not in re.search(r'<input type="file"[^>]*>', html).group(0)       # the user picks camera or gallery
    assert 'id="mms-chips"' in html and 'id="mms-meter"' in html and 'id="mms-live"' in html and 'aria-live="polite"' in html
    assert 'id="drop-overlay"' in html and 'id="mms-subject"' in html and 'maxlength="40"' in html
    assert re.search(r'<dialog class="lightbox" id="lightbox"', html)
    for lab in ("Previous image", "Next image", "Download image", "Close image"):
        assert f'aria-label="{lab}"' in html
    assert not lint_html(html, "/conversation")
    # the page's own CSP is untouched: previews use data: URLs, which img-src already allows
    assert r.headers["Content-Security-Policy"].startswith("default-src 'self'; script-src 'self'")
    assert "blob:" not in r.headers["Content-Security-Policy"]


def test_scripts_and_stylesheet_order(user_client):
    html, _ = page(user_client, "/conversations")
    order = [html.index(f"{n}.js") for n in ("compose", "threadmodel", "convmodel", "attachmodel", "mmsfit", "lightbox", "mms",
                                              "conversations")]
    assert order == sorted(order)
    assert html.index("mms.css") < html.index("</head>")


def test_mms_scripts_are_dom_glue_and_csp_safe():
    for name in ("mms.js", "lightbox.js", "attachmodel.js", "mmsfit.js"):
        js = (STATIC / name).read_text()
        code = "\n".join(l for l in js.splitlines() if not l.lstrip().startswith("//"))
        assert not re.search(r"innerHTML|insertAdjacentHTML|outerHTML|document\.write|eval\(|new Function|localStorage|"
                             r"sessionStorage|console\.|createObjectURL|setAttribute\(\s*[\"']style", code), name
    mms = (STATIC / "mms.js").read_text()
    assert "SG.clean(" in mms and "toDataURL" in (STATIC / "mmsfit.js").read_text()
    assert 'loading: "lazy"' in mms and 'preload: "none"' in mms


def test_mms_css_uses_theme_tokens_only():
    css = (STATIC / "mms.css").read_text()
    assert "--bg:" not in css and "--fg:" not in css                    # tokens are defined only in app.css
    colours = re.findall(r"#[0-9a-fA-F]{3,6}\b", css)
    assert colours == ["#000"], colours                                    # video letterbox only
