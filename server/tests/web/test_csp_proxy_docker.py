"""Opt-in (SMSGW_PROXY_DOCKER=1, needs docker + the nginx and caddy images): run the snippets printed in
docs/self-hosting.md against a live app and check exactly ONE Content-Security-Policy header comes back on /login
(the loosened one) while other paths keep the strict one."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("SMSGW_PROXY_DOCKER") != "1" or not shutil.which("docker"),
                                reason="set SMSGW_PROXY_DOCKER=1 (needs docker) to run the proxy snippet checks")

ROOT = Path(__file__).resolve().parents[3]
APP_PORT, NGINX_PORT, CADDY_PORT, LOCAL_PORT = 18089, 18090, 18091, 18092
CFG = {"apiKey": "FIXTURE-WEB-KEY", "authDomain": "example-project-0000.firebaseapp.com", "appId": "1:000000000000:web:0",
       "projectId": "example-project-0000"}


def _headers(port, path):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    op = urllib.request.build_opener(NoRedirect)
    try:
        r = op.open(f"http://127.0.0.1:{port}{path}", timeout=5)
    except urllib.error.HTTPError as e:
        r = e
    return r.headers.get_all("Content-Security-Policy") or []


def _wait(port):
    for _ in range(40):
        try:
            _headers(port, "/healthz")
            return
        except OSError:
            time.sleep(0.25)
    raise AssertionError(f"nothing listening on {port}")


@pytest.fixture
def live_app(env, monkeypatch):
    from werkzeug.serving import make_server
    import smsgw.api.web as web
    app, admin, csrf = env
    assert admin.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": True, "project_id": CFG["projectId"],
                                                                 "web_config": CFG}).status_code == 200
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)
    srv = make_server("127.0.0.1", APP_PORT, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _wait(APP_PORT)
    yield
    srv.shutdown()


def _run(name, *args):
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "host", *args], check=True,
                   capture_output=True)
    time.sleep(2.5)


def _stop(name):
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _snippet(lang, marker):
    sh = (ROOT / "docs" / "self-hosting.md").read_text()
    return next(b for b in re.findall(rf"```{lang}\n(.*?)```", sh, re.S) if marker in b)


def _check(port, ov_domain="example-project-0000.firebaseapp.com"):
    login = _headers(port, "/login")
    assert len(login) == 1, login
    assert "script-src 'self' https://apis.google.com;" in login[0] and ov_domain in login[0]
    other = _headers(port, "/signup")
    assert len(other) == 1 and "apis.google.com" not in other[0]


def test_nginx_snippet_from_the_docs_replaces_the_header(live_app):
    block = _snippet("nginx", "location = /login").replace("8080", str(APP_PORT)).replace("<authDomain>", CFG["authDomain"])
    conf = ("events {}\nhttp {\n server {\n  listen %d;\n%s\n  location / {\n   proxy_pass http://127.0.0.1:%d;\n"
            "   proxy_set_header Host $host;\n  }\n }\n}\n") % (NGINX_PORT, block, APP_PORT)
    with tempfile.TemporaryDirectory() as d:
        Path(d, "nginx.conf").write_text(conf)
        _run("t26-it-nginx", "-v", f"{d}/nginx.conf:/etc/nginx/nginx.conf:ro", "nginx:1.27-alpine")
        try:
            _check(NGINX_PORT)
        finally:
            _stop("t26-it-nginx")


def test_caddy_snippet_from_the_docs_replaces_the_header(live_app):
    block = (_snippet("caddyfile", "handle /login").replace("8080", str(APP_PORT))
             .replace("<authDomain>", CFG["authDomain"]).replace("example.org", f":{CADDY_PORT}"))
    with tempfile.TemporaryDirectory() as d:
        Path(d, "Caddyfile").write_text("{\n\tadmin off\n\tauto_https off\n}\n" + block)
        _run("t26-it-caddy", "-v", f"{d}/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy:2-alpine")
        try:
            _check(CADDY_PORT)
        finally:
            _stop("t26-it-caddy")


def test_localhost_one_liner_from_the_docs(live_app):
    sh = (ROOT / "docs" / "self-hosting.md").read_text()
    line = re.search(r"```sh\n\s*(docker run --rm --network host caddy:2-alpine caddy reverse-proxy[^\n]*)\n", sh).group(1)
    line = line.replace("8080", str(APP_PORT)).replace(":8081", f":{LOCAL_PORT}").replace("<authDomain>", CFG["authDomain"])
    import shlex
    argv = shlex.split(line.replace("docker run --rm", "docker run -d --rm --name t26-it-local"))
    subprocess.run(argv, check=True, capture_output=True)
    time.sleep(3)
    try:
        login = _headers(LOCAL_PORT, "/login")
        assert len(login) == 1 and "script-src 'self' https://apis.google.com;" in login[0]
        assert len(_headers(APP_PORT, "/login")) == 1 and "apis.google.com" not in _headers(APP_PORT, "/login")[0]
    finally:
        _stop("t26-it-local")
