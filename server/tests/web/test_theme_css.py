"""Task 33: colour tokens per theme (contrast, structure) and table-cell alignment rules in app.css."""
import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static" / "app.css").read_text()


def _block(selector_re):
    """Declarations of the first rule whose selector matches `selector_re` (brace-balanced, top level or inside @media)."""
    m = re.search(selector_re + r"\s*\{([^{}]*)\}", CSS)
    assert m, f"no rule for {selector_re}"
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", m.group(1))), m.group(1)


LIGHT, LIGHT_RAW = _block(r':root,\s*:root\[data-theme="light"\]')
DARK, DARK_RAW = _block(r':root\[data-theme="dark"\]')
DARK_MEDIA, _ = _block(r':root:not\(\[data-theme="light"\]\):not\(\[data-theme="dark"\]\)')


def _lum(hexv):
    h = hexv.strip().lstrip("#")
    assert len(h) == 6, hexv
    ch = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    ch = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


TEXT_PAIRS = [("fg", "bg"), ("fg", "card"), ("muted", "bg"), ("muted", "card"), ("accent", "bg"), ("accent", "card"),
              ("accent-fg", "accent"), ("danger", "bg"), ("danger", "card"), ("danger-fg", "danger"), ("ok", "bg"),
              ("ok", "card"), ("warn", "bg"), ("warn", "card"), ("setup-ok", "card"), ("setup-bad", "card"),
              ("setup-opt", "card"), ("setup-ok", "bg"), ("setup-bad", "bg"), ("setup-opt", "bg"), ("tip-fg", "tip-bg"),
              ("fg", "code-bg"), ("link", "bg"), ("link", "card")]
UI_PAIRS = [("border-strong", "card"), ("border-strong", "bg"), ("accent", "card"), ("accent", "bg"), ("danger", "card"),
            ("ok", "card"), ("warn", "card"), ("setup-ok", "card"), ("setup-bad", "card"), ("setup-opt", "card"),
            ("tip-bg", "bg"), ("tip-bg", "card")]


def test_each_theme_defines_the_same_tokens():
    assert set(LIGHT) == set(DARK), set(LIGHT) ^ set(DARK)
    for needed in ("bg", "fg", "muted", "card", "line", "border-strong", "accent", "accent-fg", "danger", "danger-fg", "ok",
                   "warn", "setup-ok", "setup-bad", "setup-opt", "tip-bg", "tip-fg", "code-bg", "link", "focus"):
        assert f"--{needed}" in LIGHT, needed


def test_system_dark_media_rule_matches_the_explicit_dark_theme():
    assert DARK_MEDIA == DARK
    assert re.search(r"@media \(prefers-color-scheme: dark\)\s*\{\s*:root:not\(\[data-theme=\"light\"\]\)", CSS)
    # tokens are defined only in those three places
    assert len(re.findall(r"--bg\s*:", CSS)) == 3


def test_color_scheme_declared_per_theme():
    assert "color-scheme: light" in LIGHT_RAW and "color-scheme: dark" in DARK_RAW


@pytest.mark.parametrize("theme,tokens", [("light", LIGHT), ("dark", DARK)])
def test_text_contrast_is_at_least_aa(theme, tokens):
    bad = [(a, b, round(contrast(tokens["--" + a], tokens["--" + b]), 2)) for a, b in TEXT_PAIRS
           if contrast(tokens["--" + a], tokens["--" + b]) < 4.5]
    assert not bad, f"{theme}: {bad}"


@pytest.mark.parametrize("theme,tokens", [("light", LIGHT), ("dark", DARK)])
def test_icon_and_border_contrast_is_at_least_3_to_1(theme, tokens):
    bad = [(a, b, round(contrast(tokens["--" + a], tokens["--" + b]), 2)) for a, b in UI_PAIRS
           if contrast(tokens["--" + a], tokens["--" + b]) < 3.0]
    assert not bad, f"{theme}: {bad}"


@pytest.mark.parametrize("theme,tokens", [("light", LIGHT), ("dark", DARK)])
def test_weakest_pair_in_each_theme_clears_its_threshold(theme, tokens):
    """The numbers quoted in the report: the weakest text pair is >= 4.5 and the weakest icon/border pair >= 3 (and the
    pair lists are not empty, so a refactor cannot make this vacuous)."""
    assert len(TEXT_PAIRS) >= 20 and len(UI_PAIRS) >= 10
    worst_text = min((contrast(tokens["--" + a], tokens["--" + b]), a, b) for a, b in TEXT_PAIRS)
    worst_ui = min((contrast(tokens["--" + a], tokens["--" + b]), a, b) for a, b in UI_PAIRS)
    assert worst_text[0] >= 4.5, (theme, worst_text)
    assert worst_ui[0] >= 3.0, (theme, worst_ui)


# ---- tables --------------------------------------------------------------------------------------------------------------

def _rule(selector_re):
    m = re.search(r"(?:^|\})\s*(" + selector_re + r")\s*\{([^{}]*)\}", CSS, re.M)
    assert m, selector_re
    return m.group(2)


def test_all_table_cells_are_vertically_centred():
    body = _rule(r"th,\s*td")
    assert re.search(r"vertical-align:\s*middle", body)
    assert "vertical-align: top" not in CSS
    assert "vertical-align:top" not in CSS


def test_actions_cell_is_one_centred_flex_row():
    body = _rule(r"\.row-actions")
    for want in (r"display:\s*flex", r"align-items:\s*center", r"flex-wrap:\s*wrap", r"gap:\s*[\d.]+rem"):
        assert re.search(want, body), want


def test_badges_and_checkboxes_in_cells_are_centred():
    assert re.search(r"td\s+\.badge[^{]*\{[^}]*vertical-align:\s*middle", CSS)
    assert re.search(r"td\s+input\[type=checkbox\][^{]*\{[^}]*vertical-align:\s*middle", CSS)


# ---- Task 35: pager / toolbar rows and the mobile actions column ---------------------------------------------------------------
def test_pager_and_action_rows_are_vertically_centred_flex_rows():
    for sel in (r"\.pager", r"\.actions"):
        body = _rule(sel)
        for want in (r"display:\s*flex", r"align-items:\s*center", r"gap:\s*[\d.]+rem"):
            assert re.search(want, body), (sel, want)
    assert re.search(r"\.wizard-pager\s*\{[^}]*align-items:\s*center", CSS)
    # the filter form keeps flex-end on purpose: its buttons line up with the INPUT, not with the label above it
    assert re.search(r"\.inline-form\s*\{[^}]*align-items:\s*flex-end", CSS)


def test_users_pager_markup_uses_the_pager_row():
    html = (Path(__file__).resolve().parents[2] / "smsgw" / "web" / "templates" / "admin_users.html").read_text()
    m = re.search(r'<(?:p|div) class="pager"[^>]*>.*?id="pageinfo".*?</(?:p|div)>', html, re.S)
    assert m and 'icon_button("prev"' in m.group(0) and 'icon_button("next"' in m.group(0)


def test_actions_column_is_sticky_on_narrow_screens():
    m = re.search(r"@media \(max-width:\s*40rem\)\s*\{\s*td\.actions-col,\s*th\.actions-col\s*\{([^}]*)\}", CSS)
    assert m, "no mobile rule for the actions column"
    assert re.search(r"position:\s*sticky", m.group(1)) and re.search(r"right:\s*0", m.group(1)) and "background" in m.group(1)
