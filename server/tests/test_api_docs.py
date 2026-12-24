"""docs/api.md must mention every registered /api/v1 route (method + path), so the doc cannot rot."""
import re
from pathlib import Path

from e2e_helpers import make_app
from jobs.conftest import Clock

API_MD = Path(__file__).resolve().parents[2] / "docs" / "api.md"
_IGNORED_METHODS = {"HEAD", "OPTIONS"}


def _heading_keys(text: str) -> set[tuple[str, str]]:
    """Endpoint headings look like: ### `GET /api/v1/foo/{id}`  (flask <x> converters written as {x})."""
    out = set()
    for m in re.finditer(r"^#{2,4} `([A-Z]+(?:, [A-Z]+)*) (/api/v1[^`]*)`", text, re.M):
        for method in m.group(1).split(", "):
            out.add((method, m.group(2)))
    return out


def test_every_api_v1_route_is_documented(tmp_path):
    app, *_ = make_app(tmp_path, Clock())
    documented = _heading_keys(API_MD.read_text())
    missing = []
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1"):
            continue
        path = re.sub(r"<(?:[^:>]+:)?([^>]+)>", r"{\1}", rule.rule)
        for method in rule.methods - _IGNORED_METHODS:
            if (method, path) not in documented:
                missing.append(f"{method} {path}")
    assert not missing, "undocumented routes in docs/api.md:\n" + "\n".join(sorted(missing))


def test_documented_routes_exist(tmp_path):
    app, *_ = make_app(tmp_path, Clock())
    real = set()
    for rule in app.url_map.iter_rules():
        path = re.sub(r"<(?:[^:>]+:)?([^>]+)>", r"{\1}", rule.rule)
        for method in rule.methods - _IGNORED_METHODS:
            real.add((method, path))
    stale = sorted(f"{m} {p}" for m, p in _heading_keys(API_MD.read_text()) if (m, p) not in real)
    assert not stale, "docs/api.md documents routes that no longer exist:\n" + "\n".join(stale)


def test_env_example_lists_every_setting():
    import re
    cfg = (Path(__file__).resolve().parents[1] / "smsgw" / "config.py").read_text()
    names = set(re.findall(r'"([A-Z][A-Z0-9_]+)"', cfg)) - {"AU"}
    example = (Path(__file__).resolve().parents[1] / ".env.example").read_text()
    listed = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", example, re.M))
    assert names, "no env names found in config.py"
    assert not names - listed, f".env.example is missing: {sorted(names - listed)}"


def test_device_removal_contract_is_documented():
    text = API_MD.read_text()
    for needle in ("device_unknown", "device_revoked", "device authentication failed", '"confirm":"remove"',
                   "phone_notified", "fcm_unconfigured", "push_failed", "not_pushable", "`unpair`",
                   "test-vectors-unpair.json", "Device authentication errors"):
        assert needle in text, needle
