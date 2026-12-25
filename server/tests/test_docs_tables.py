"""Docs hygiene: markdown tables must not be cut short by a stray paragraph (rows after it render as literal pipes)."""
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
SELF_HOSTING = DOCS / "self-hosting.md"
CONFIG_PY = Path(__file__).resolve().parents[1] / "smsgw" / "config.py"
ENV_TABLE_NAMES = ["PUBLIC_URL", "DATABASE_URL", "MASTER_KEY_FILE", "SERVER_KEY_FILE", "IDENTITY_PROVIDER", "FIREBASE_PROJECT_ID",
                   "SIGNUP_ENABLED", "SIGNUP_REQUIRES_APPROVAL", "ALLOW_PRIVATE_WEBHOOKS", "TRUST_PROXY", "FCM_SERVICE_ACCOUNT",
                   "SMTP_", "CONTACTS_REFRESH_S"]


def _broken_tables(text: str) -> list[str]:
    """Orphan table rows: a `|` row whose previous line is not a table line and which is not itself a table header
    (a header row is followed by the `|---|` separator). Such a row follows a table that something cut short, so it
    renders as literal pipe text."""
    lines = text.split("\n")
    sep = re.compile(r"^\|[\s:|-]+\|?\s*$")
    problems, in_fence = [], False
    for i, line in enumerate(lines):
        if line.startswith("```"):
            in_fence = not in_fence
        if in_fence or not line.startswith("|") or sep.match(line):
            continue
        prev_is_table = i > 0 and lines[i - 1].startswith("|")
        is_header = i + 1 < len(lines) and sep.match(lines[i + 1]) is not None
        if not prev_is_table and not is_header:
            problems.append(f"line {i + 1}: table row outside any table: {line[:40]}")
    return problems


def test_self_hosting_env_table_is_contiguous_and_complete():
    lines = SELF_HOSTING.read_text().split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("| Variable |"))
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    table = "\n".join(lines[start:end])
    for name in ENV_TABLE_NAMES:
        assert f"`{name}" in table, f"{name} is missing from (or fell out of) the env-var table"
    # nothing pipe-shaped may follow the table's end before the next heading (rows that rendered as literal text)
    tail = []
    for l in lines[end:]:
        if l.startswith("#"):
            break
        tail.append(l)
    assert not [l for l in tail if l.startswith("|")], "table rows after the end of the env-var table"
    # and every env var read by config.py that the table documents really exists in config.py
    src = CONFIG_PY.read_text()
    for name in ENV_TABLE_NAMES:
        assert name in src, f"{name} is documented but not read by config.py"


def test_no_doc_has_a_table_broken_by_a_wedged_paragraph():
    bad = {}
    for md in sorted(DOCS.glob("*.md")):
        found = _broken_tables(md.read_text())
        if found:
            bad[md.name] = found
    assert not bad, bad


def test_the_table_checker_catches_the_original_bug():
    broken = "| A | B |\n|---|---|\n| 1 | 2 |\n\nA paragraph.\n\n| 3 | 4 |\n"
    assert _broken_tables(broken)
    assert not _broken_tables("| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\ntext\n")
