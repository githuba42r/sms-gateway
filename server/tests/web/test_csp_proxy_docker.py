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
                                reason="set SMSGW_PROXY_DOCKER=1 (needs docker, curl, openssl) to run the proxy snippet checks")

ROOT = Path(__file__).resolve().parents[3]
APP_PORT, NGINX_PORT, CADDY_PORT, LOCAL_PORT = 18189, 18190, 18191, 18192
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
    yield app
    app.extensions["smsgw"].live.close_all()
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


def _sse_through(app, url, *curl_args):
    """Task 48: a live event published in the app reaches a client through the proxy at once (no buffering) and the stream
    is not compressed even when the client offers gzip."""
    import queue
    ns = app.extensions["smsgw"]
    acct = ns.repos.accounts.by_username("ssecheck") or ns.repos.accounts.create("ssecheck", status="active", now=1)
    tok = ns.services.tokens.issue_token(acct.id, {"read"}, None, "sse")
    p = subprocess.Popen(["curl", "-skN", "-D", "-", "--max-time", "10", "-H", f"Authorization: Bearer {tok}",
                          "-H", "Accept-Encoding: gzip, br", *curl_args, url + "/api/v1/events"],
                         stdout=subprocess.PIPE, text=True)
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(line) for line in p.stdout], daemon=True).start()
    try:
        got, end = [], time.monotonic() + 5
        while not any("retry: 3000" in l for l in got) and time.monotonic() < end:
            try:
                got.append(q.get(timeout=0.2))
            except queue.Empty:
                pass
        assert any("retry: 3000" in l for l in got), got
        t0 = time.monotonic()
        ns.live.publish(acct.id, "job.updated", {"job_id": "proxy-probe", "device_id": None, "state": "queued"})
        while not any("proxy-probe" in l for l in got) and time.monotonic() < t0 + 3:
            try:
                got.append(q.get(timeout=0.1))
            except queue.Empty:
                pass
        assert any("proxy-probe" in l for l in got), got
        assert time.monotonic() - t0 < 2.0
        head = "".join(got).lower()
        assert "content-type: text/event-stream" in head and "content-encoding" not in head, head
    finally:
        p.kill()


def _body_limits_through(url, *curl_args):
    """Task 66 (M3): the proxy passes each upload route's largest legitimate body to the app (the app answers: JSON) and
    refuses a body above its own cap itself (413, not the app's JSON)."""
    mib = 1024 * 1024
    with tempfile.TemporaryDirectory() as d:
        def post(method, path, size):
            f = Path(d, f"b{size}")
            if not f.exists():
                f.write_bytes(b"x" * size)
            out = subprocess.run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code} %{content_type}", "-X", method,
                                  "-H", "Expect:", "-H", "Content-Type: application/octet-stream", "--data-binary", f"@{f}",
                                  *curl_args, url + path], capture_output=True, text=True, timeout=60).stdout
            code, _, ctype = out.partition(" ")
            return int(code), ctype
        for method, path, size in (("POST", "/api/v1/attachments", 2 * mib + 4096),
                                   ("POST", "/api/v1/device/messages", 8 * mib + 4096),
                                   ("PUT", "/api/v1/device/messages/abc123/parts/0", 8 * mib + 4096),
                                   ("POST", "/api/v1/auth/login", mib - 4096)):
            code, ctype = post(method, path, size)
            assert "application/json" in ctype, (path, size, code, ctype)          # reached the app
        for method, path, size in (("POST", "/api/v1/auth/login", 2 * mib), ("POST", "/api/v1/attachments", 4 * mib),
                                   ("POST", "/api/v1/device/messages", 10 * mib),
                                   ("PUT", "/api/v1/device/messages/abc123/parts/0", 10 * mib)):
            code, ctype = post(method, path, size)
            assert code == 413 and "application/json" not in ctype, (path, size, code, ctype)   # the proxy refused it


def _log_ok(read_log):
    log = read_log()
    assert "/healthz" in log and "SECRETTOKEN" not in log, log


def test_full_nginx_config_from_the_docs(live_app):
    """The complete config printed in docs/self-hosting.md: nginx -t, ONE csp header on /login, tokens not logged."""
    conf = (_snippet("nginx", "map $request_uri $smsgw_loggable").replace("listen 80;", "listen %d;" % (NGINX_PORT + 10))
            .replace("listen [::]:80;", "listen [::]:%d;" % (NGINX_PORT + 10))
            .replace("listen 443 ssl http2;", "listen %d ssl http2;" % NGINX_PORT).replace("listen [::]:443 ssl http2;", "listen [::]:%d ssl http2;" % NGINX_PORT)
            .replace("127.0.0.1:8080", f"127.0.0.1:{APP_PORT}").replace("<authDomain>", CFG["authDomain"]))
    with tempfile.TemporaryDirectory() as d:                      # throw-away self-signed certificate, never committed
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=sms.example.com",
                        "-keyout", f"{d}/privkey.pem", "-out", f"{d}/fullchain.pem"], check=True, capture_output=True)
        Path(d, "sms.conf").write_text(conf)
        mounts = ["-v", f"{d}/sms.conf:/etc/nginx/conf.d/default.conf:ro",
                  "-v", f"{d}:/etc/letsencrypt/live/sms.example.com:ro"]
        t = subprocess.run(["docker", "run", "--rm", *mounts, "nginx:1.27-alpine", "nginx", "-t"], capture_output=True, text=True)
        assert t.returncode == 0 and "test is successful" in t.stderr, t.stderr
        _run("t28-it-nginx", *mounts, "nginx:1.27-alpine")
        try:
            import ssl
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

            def hdrs(path):
                try:
                    r = urllib.request.urlopen(f"https://127.0.0.1:{NGINX_PORT}{path}", context=ctx, timeout=5)
                except urllib.error.HTTPError as e:
                    r = e
                return r.headers.get_all("Content-Security-Policy") or []
            login = hdrs("/login")
            assert len(login) == 1 and "script-src 'self' https://apis.google.com;" in login[0] and CFG["authDomain"] in login[0]
            other = hdrs("/signup")
            assert len(other) == 1 and "apis.google.com" not in other[0]
            _sse_through(live_app, f"https://127.0.0.1:{NGINX_PORT}")
            _body_limits_through(f"https://127.0.0.1:{NGINX_PORT}")
            for p in ("/invite/SECRETTOKEN-1", "/verify-email/SECRETTOKEN-2", "/totp/recover/SECRETTOKEN-3", "/healthz"):
                hdrs(p)
            _log_ok(lambda: subprocess.run(["docker", "exec", "t28-it-nginx", "cat", "/var/log/nginx/sms.example.com.access.log"],
                                           capture_output=True, text=True).stdout)
        finally:
            _stop("t28-it-nginx")


def test_full_caddyfile_from_the_docs(live_app):
    text = (_snippet("caddyfile", "log_skip @tokens").replace("127.0.0.1:8080", f"127.0.0.1:{APP_PORT}")
            .replace("<authDomain>", CFG["authDomain"]).replace("\nsms.example.com {", f"\nsms.example.com:{CADDY_PORT + 10} {{"))
    with tempfile.TemporaryDirectory() as d:
        Path(d, "Caddyfile").write_text("{\n\tadmin off\n\tlocal_certs\n\thttp_port %d\n\thttps_port %d\n}\n" % (CADDY_PORT + 20, CADDY_PORT + 10) + text)
        v = subprocess.run(["docker", "run", "--rm", "-v", f"{d}/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy:2-alpine",
                            "caddy", "validate", "--config", "/etc/caddy/Caddyfile"], capture_output=True, text=True)
        assert v.returncode == 0 and "Valid configuration" in v.stdout + v.stderr, v.stderr[-800:]
        _run("t28-it-caddy", "-v", f"{d}/Caddyfile:/etc/caddy/Caddyfile:ro", "caddy:2-alpine")
        time.sleep(3)
        try:
            import ssl
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

            def hdrs(path):                       # SNI matters for Caddy's local certificate: let curl resolve the name
                out = subprocess.run(["curl", "-skI", "--resolve", f"sms.example.com:{CADDY_PORT + 10}:127.0.0.1",
                                      f"https://sms.example.com:{CADDY_PORT + 10}{path}"], capture_output=True, text=True).stdout
                return [l.split(":", 1)[1].strip() for l in out.splitlines() if l.lower().startswith("content-security-policy:")]
            login = hdrs("/login")
            assert len(login) == 1 and "script-src 'self' https://apis.google.com;" in login[0]
            other = hdrs("/signup")
            assert len(other) == 1 and "apis.google.com" not in other[0]
            _sse_through(live_app, f"https://sms.example.com:{CADDY_PORT + 10}",
                         "--resolve", f"sms.example.com:{CADDY_PORT + 10}:127.0.0.1")
            _body_limits_through(f"https://sms.example.com:{CADDY_PORT + 10}",
                                 "--resolve", f"sms.example.com:{CADDY_PORT + 10}:127.0.0.1")
            for p in ("/invite/SECRETTOKEN-1", "/verify-email/SECRETTOKEN-2", "/totp/recover/SECRETTOKEN-3", "/healthz"):
                hdrs(p)
            _log_ok(lambda: subprocess.run(["docker", "logs", "t28-it-caddy"], capture_output=True, text=True).stderr
                    + subprocess.run(["docker", "logs", "t28-it-caddy"], capture_output=True, text=True).stdout)
        finally:
            _stop("t28-it-caddy")


def test_step5_excerpts_nginx_and_caddy_still_replace_the_header(live_app):
    block = next(b for b in re.findall(r"```nginx\n(.*?)```", (ROOT / "docs" / "self-hosting.md").read_text(), re.S)
                 if "location = /login" in b and "ssl_certificate" not in b)
    block = block.replace("8080", str(APP_PORT)).replace("<authDomain>", CFG["authDomain"])
    conf = ("events {}\nhttp {\n server {\n  listen %d;\n%s\n  location / {\n   proxy_pass http://127.0.0.1:%d;\n"
            "   proxy_set_header Host $host;\n  }\n }\n}\n") % (NGINX_PORT, block, APP_PORT)
    with tempfile.TemporaryDirectory() as d:
        Path(d, "nginx.conf").write_text(conf)
        _run("t26-it-nginx", "-v", f"{d}/nginx.conf:/etc/nginx/nginx.conf:ro", "nginx:1.27-alpine")
        try:
            _check(NGINX_PORT)
        finally:
            _stop("t26-it-nginx")
    block = (_snippet("caddyfile", "example.org").replace("8080", str(APP_PORT))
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
