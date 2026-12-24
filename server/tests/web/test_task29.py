"""Task 29: fixes from the review of Tasks 26+27 (stored-but-unusable key, SDK-aware setup status, file-sourced key
409s, atomic client options, hub summary, push detail, clear_check, nginx /login headers, bearer + zero-mint tests)."""
import json
import re
import threading
from pathlib import Path

import pytest

from e2e_helpers import user_session
from test_tokens_and_fcm import GOOD_SA, OPTS, PRIV, _no_file_env

WEB = {"apiKey": "FIXTURE-WEB-KEY-0000", "authDomain": "example-project-0000.firebaseapp.com",
       "appId": "1:000000000000:web:0000", "projectId": "example-project-0000"}
SDK_TEXT = "Firebase script bundle is not vendored on this server (run server/tools/vendor_firebase.sh)"


def _items(c):
    r = c.get("/api/v1/admin/setup-status")
    assert r.status_code == 200, r.json
    return {i["id"]: i for i in r.json["items"]}


def _store_then_break(app, c, csrf):
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200
    ns = app.extensions["smsgw"]
    ns.repos.settings.set("fcm_service_account", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")    # damaged / wrong master key
    ns.fcm.invalidate()
    return ns


# ---------------- I1: stored-but-unusable key ----------------
def test_i1_status_reports_stored_unusable_with_a_safe_error(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    _store_then_break(app, c, csrf)
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is False and j["stored"] is True and j["source"] == "db"
    assert j["stored_unusable"] is True and j["stored_ts"] is not None
    assert "decrypt" in j["stored_error"] and "Reset" in j["stored_error"] and "upload the key again" not in j["stored_error"]
    text = json.dumps(j)
    assert PRIV not in text and "svc@proj-1" not in text and "AAAAAAAA" not in text


def test_i1_status_flags_when_nothing_or_a_good_key_is_stored(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    j = c.get("/api/v1/admin/fcm").json
    assert (j["stored"], j["stored_unusable"], j["stored_error"], j["source"]) == (False, False, None, None)
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    j = c.get("/api/v1/admin/fcm").json
    assert (j["stored"], j["stored_unusable"], j["stored_error"], j["configured"]) == (True, False, None, True)


def test_i1_put_stays_409_while_stored_and_reset_clears_the_dead_end(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    _store_then_break(app, c, csrf)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert r.status_code == 409 and r.json["error"] == "already_configured" and "Reset" in r.json["detail"]
    assert c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"}).status_code == 200
    j = c.get("/api/v1/admin/fcm").json
    assert j["stored"] is False and j["stored_unusable"] is False and j["source"] is None
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200


def test_i1_reinit_on_a_stored_unusable_key_reports_the_reset_first_error(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    _store_then_break(app, c, csrf)
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 422 and "upload the key again" not in r.json["detail"] and "Reset" in r.json["detail"]


def test_i1_stage_error_texts_say_reset_first_for_a_stored_key():
    from smsgw.fcm import _describe_load_error
    for stage in ("decrypt", "fields"):
        t = _describe_load_error(stage, ValueError("x"), "db")
        assert "Reset" in t and "upload the key again" not in t and "store it" not in t
        assert "FCM_SERVICE_ACCOUNT" in _describe_load_error(stage, ValueError("x"), "file")


# ---------------- I2: authentication needs the vendored SDK ----------------
@pytest.mark.parametrize("enabled,configured,sdk", [(e, c_, s) for e in (False, True) for c_ in (False, True) for s in (False, True)])
def test_i2_authentication_item_all_combinations(tmp_path, clock, monkeypatch, enabled, configured, sdk):
    from smsgw.api import web
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: sdk)
    app, c, csrf = _no_file_env(tmp_path, clock)
    body = {}
    if configured:
        body.update(project_id="example-project-0000", web_config=WEB)
    body["firebase_enabled"] = enabled
    if configured or enabled:
        c.put("/api/v1/admin/auth", headers=csrf, json=body)
    item = _items(c)["authentication"]
    ready = enabled and configured
    assert item["state"] == ("complete" if ready and sdk else "todo"), (enabled, configured, sdk)
    if ready and not sdk:
        assert item["detail"] == SDK_TEXT
    else:
        assert "not vendored" not in item["detail"]


# ---------------- I3: file-sourced service account ----------------
def test_i3_put_service_account_while_file_sourced_is_409_and_stores_nothing(env):
    app, c, csrf = env           # env: the key comes from the FCM_SERVICE_ACCOUNT file
    ns = app.extensions["smsgw"]
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert r.status_code == 409 and r.json["error"] == "file_sourced"
    assert "FCM_SERVICE_ACCOUNT" in r.json["detail"] and "restart" in r.json["detail"]
    assert ns.repos.settings.get("fcm_service_account") is None
    # combined PUT stores neither
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    assert r.status_code == 409 and ns.repos.settings.get("fcm_client_options") is None
    # client options alone still work
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code == 200


def test_i3_409_path_performs_zero_token_mints(env, monkeypatch):
    app, c, csrf = env
    ns = app.extensions["smsgw"]
    mints = []
    import smsgw.api.v1_account as acc
    real = acc.validate_service_account
    monkeypatch.setattr(acc, "validate_service_account", lambda *a, **k: mints.append(1) or real(*a, **k))
    ns.fcm.set_token_source_factory(lambda info: (lambda: mints.append(1) or "tok"))
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 409
    assert mints == []


def test_already_configured_409_performs_zero_token_mints(tmp_path, clock, monkeypatch):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200
    mints = []
    import smsgw.api.v1_account as acc
    monkeypatch.setattr(acc, "validate_service_account", lambda *a, **k: mints.append(1))
    app.extensions["smsgw"].fcm.set_token_source_factory(lambda info: (lambda: mints.append(1) or "tok"))
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": {**GOOD_SA, "project_id": "p2"}})
    assert r.status_code == 409 and r.json["error"] == "already_configured" and mints == []


def test_delete_on_file_sourced_key_is_409_without_audit_and_keeps_last_check(env):
    app, c, csrf = env
    ns = app.extensions["smsgw"]
    ns.fcm.record_check(True, 123)
    before = len(c.get("/api/v1/admin/audit?limit=200").json["entries"])
    r = c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"})
    assert r.status_code == 409 and r.json["error"] == "file_sourced"
    assert len(c.get("/api/v1/admin/audit?limit=200").json["entries"]) == before
    assert ns.fcm.last_check == {"ok": True, "ts": 123}


def test_clear_check_method_exists_and_is_used():
    from smsgw.fcm import FcmProvider
    p = FcmProvider.__new__(FcmProvider)
    p.last_check = {"ok": True, "ts": 1}
    p.clear_check()
    assert p.last_check is None
    src = (Path(__file__).resolve().parents[2] / "smsgw" / "api" / "v1_account.py").read_text()
    assert "fcm.last_check = None" not in src and "fcm.clear_check()" in src


# ---------------- minors ----------------
def test_client_options_save_is_atomic_against_a_concurrent_writer(tmp_path, clock, monkeypatch):
    app, c, csrf = _no_file_env(tmp_path, clock)
    repo = app.extensions["smsgw"].repos.settings
    repo.set("fcm_client_options", json.dumps({"projectId": "half"}))      # fewer than four values saved
    rival = json.dumps({**OPTS, "projectId": "rival"})
    real_get, fired = repo.get, []

    def racing_get(key):
        v = real_get(key)
        if key == "fcm_client_options" and not fired:
            fired.append(1)
            repo.set(key, rival)              # another admin saves between our check and our write
        return v
    monkeypatch.setattr(repo, "get", racing_get)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    monkeypatch.undo()
    assert r.status_code == 409 and r.json["error"] == "already_configured"
    assert repo.get("fcm_client_options") == rival


def test_concurrent_client_option_saves_have_exactly_one_winner(tmp_path, clock):
    app, c0, csrf0 = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    ns.repos.settings.set("fcm_client_options", json.dumps({"projectId": "half"}))
    results, barrier = [], threading.Barrier(2)

    def go(i):
        c = app.test_client()
        c.post("/api/v1/auth/login", json={"username": "boss", "password": "correct horse battery"})
        h = {"X-CSRF-Token": c.get("/api/v1/auth/csrf").json["csrf_token"]}
        barrier.wait()
        results.append((i, c.put("/api/v1/admin/fcm", headers=h, json={"client_options": {**OPTS, "projectId": f"p{i}"}}).status_code))
    ts = [threading.Thread(target=go, args=(i,)) for i in (1, 2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    codes = sorted(s for _, s in results)
    assert codes == [200, 409], results
    winner = [i for i, s in results if s == 200][0]
    assert json.loads(ns.repos.settings.get("fcm_client_options"))["projectId"] == f"p{winner}"


def test_setup_status_kinds_info_for_admin_and_local_signin(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    items = _items(c)
    assert items["admin"]["kind"] == "info" and items["local-signin"]["kind"] == "info"
    assert items["admin"]["state"] == "complete" and items["admin"]["detail"] == "An administrator account exists."
    assert {k for k, i in items.items() if i["kind"] == "required"} == {"push", "email"}


def test_push_detail_uses_the_real_error_for_a_broken_stored_key(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    _store_then_break(app, c, csrf)
    d = _items(c)["push"]
    assert d["state"] == "todo" and "decrypt" in d["detail"] and "Reset" in d["detail"]
    assert "Missing: the service-account key (Step 2)" not in d["detail"] and "unusable" in d["detail"]
    assert PRIV not in d["detail"]


def test_setup_status_refuses_bearer_tokens(env, user_client):
    app, c, csrf = env
    uc, ucsrf = user_client
    raw = uc.post("/api/v1/tokens", headers=ucsrf, json={"label": "t", "scopes": ["read"]}).json["token"]
    r = app.test_client().get("/api/v1/admin/setup-status", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401


def test_nginx_login_location_repeats_every_proxy_header_of_the_root_location():
    raw = (Path(__file__).resolve().parents[2] / "smsgw" / "web" / "snippets" / "nginx-full.conf").read_text()
    src = re.sub(r"[ \t]+", " ", re.sub(r"#[^\n]*", "", raw))

    def block(name):
        i = src.rindex(name)
        j = src.index("{", i)
        depth, k = 0, j
        while True:
            depth += src[k] == "{"
            depth -= src[k] == "}"
            if depth == 0:
                return src[j:k]
            k += 1
    root, login = block("location / "), block("location = /login")
    need = ["proxy_set_header Host $host", "proxy_set_header X-Real-IP $remote_addr",
            "proxy_set_header X-Forwarded-For $remote_addr", "proxy_set_header X-Forwarded-Proto $scheme",
            "proxy_http_version 1.1"]
    for n in need:
        assert n in root, ("root", n)
        assert n in login, ("login", n)


def test_csp_docs_has_no_runtime_assert():
    src = (Path(__file__).resolve().parents[2] / "smsgw" / "web" / "csp_docs.py").read_text()
    assert not re.search(r"^\s*assert\b", src, re.M)


def test_gsjson_strips_the_bom_once():
    src = (Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static" / "gsjson.js").read_text()
    assert len(re.findall(r"FEFF", src, re.I)) <= 1


def test_vendor_check_mode_fails_on_tampered_license_or_version(tmp_path):
    """Behavioural: a stub `npm`/esbuild stands in for the network build; --check must accept the untouched copy and
    reject a tampered firebase.LICENSE or VERSION."""
    import os
    import shutil
    import subprocess
    server = Path(__file__).resolve().parents[2]
    tools = tmp_path / "tools"
    (tools / "vendor").mkdir(parents=True)
    for f in ("vendor_firebase.sh", "firebase_entry.js", "APACHE-2.0.txt"):
        shutil.copy(server / "tools" / f, tools / f)
    shutil.copy(server / "tools" / "vendor" / "package.json", tools / "vendor" / "package.json")
    shutil.copy(server / "tools" / "vendor" / "package-lock.json", tools / "vendor" / "package-lock.json")
    out = tmp_path / "smsgw" / "web" / "static" / "vendor" / "firebase"
    out.mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    npm = bindir / "npm"
    npm.write_text("""#!/usr/bin/env bash
set -e
mkdir -p node_modules/.bin node_modules/firebase node_modules/esbuild node_modules/idb node_modules/tslib
echo '{"version":"9.9.9"}' > node_modules/firebase/package.json
echo '{"version":"0.0.1"}' > node_modules/esbuild/package.json
echo '{"version":"1.0.0"}' > node_modules/idb/package.json
echo '{"version":"2.0.0"}' > node_modules/tslib/package.json
echo 'idb licence' > node_modules/idb/LICENSE
echo 'tslib licence' > node_modules/tslib/LICENSE.txt
cat > node_modules/.bin/esbuild <<'EOF'
#!/usr/bin/env bash
for a in "$@"; do case "$a" in --outfile=*) echo 'window.SGFirebase=1;' > "${a#--outfile=}";; esac; done
EOF
chmod +x node_modules/.bin/esbuild
""")
    npm.chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}
    script = str(tools / "vendor_firebase.sh")

    def run(*a):
        return subprocess.run([script, *a], capture_output=True, text=True, env=env, timeout=120)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert run("--check").returncode == 0
    lic = out / "firebase.LICENSE"
    orig = lic.read_text()
    lic.write_text(orig + "\ntampered\n")
    r = run("--check")
    assert r.returncode == 1 and "MISMATCH: firebase.LICENSE" in r.stderr
    lic.write_text(orig)
    ver = out / "VERSION"
    ver.write_text("firebase=1.2.3\n")
    r = run("--check")
    assert r.returncode == 1 and "MISMATCH: VERSION" in r.stderr
