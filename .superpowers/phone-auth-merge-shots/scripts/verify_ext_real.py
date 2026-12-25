"""Extension sign-in tab (extension/src/signin.html of the MERGE worktree) against the REAL server (servepa.py PORT on, fake phone
thread approving through the real signed device API). chrome.* is stubbed (storage in localStorage, permissions granted); the page
is served from a separate static origin and Chromium runs with --disable-web-security, which stands in for the extension's host
permission (a real extension's fetches to a granted host are not subject to CORS either). Usage: verify_ext_real.py PORT SPORT"""
import asyncio, json, os, sys, threading, time, urllib.request, urllib.error
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import Browser

PORT, SPORT = int(sys.argv[1]), int(sys.argv[2])
API = f"http://127.0.0.1:{PORT}"
EXT = "/tmp/claude-1000/-home-philg-src-AndroidStudioProjects-SMSGateway/1142dc9d-e43b-4998-b367-f23a63dbe942/scratchpad/wt-merge/extension"
OUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(l, c, x=""):
    print(("  ok   " if c else "  FAIL ") + l + (f" [{x}]" if x != "" else ""))
    if not c:
        FAILS.append(l)


def http(method, path, body=None, headers=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def phone(mode, uv=True):
    assert http("POST", "/__fakephone", {"mode": mode, "uv": uv})[0] == 200


STUB = r"""
(()=>{
 const g=(k)=>{try{return JSON.parse(localStorage.getItem(k)||'{}')}catch(e){return {}}};
 const mk=(ns)=>({get:(k,cb)=>{const s=g(ns);const o={};[].concat(k).forEach(x=>{if(x in s)o[x]=s[x]});cb(o)},
   set:(v,cb)=>{const s=g(ns);Object.assign(s,v);localStorage.setItem(ns,JSON.stringify(s));cb&&cb()},
   remove:(k,cb)=>{const s=g(ns);[].concat(k).forEach(x=>delete s[x]);localStorage.setItem(ns,JSON.stringify(s));cb&&cb()}});
 window.__closed=0; window.__perm=[];
 window.chrome={storage:{local:mk('L'),session:mk('S')},
  permissions:{contains:(o,cb)=>cb(true),request:(o,cb)=>{window.__perm.push(o.origins);cb(true)}},
  tabs:{create(){},getCurrent:(cb)=>cb({id:7}),remove(){window.__closed++}},runtime:{openOptionsPage(){}}};
})();
"""


class B(Browser):
    async def val(self, sel, v):
        await self.ev(f"(()=>{{const e=document.querySelector({json.dumps(sel)});e.value={json.dumps(v)};}})()")

    async def click(self, sel):
        await self.ev(f"document.querySelector({json.dumps(sel)}).click()")

    async def txt(self, sel):
        return await self.ev(f"document.querySelector({json.dumps(sel)}).textContent")

    async def vis(self, sel):
        return await self.ev(f"!document.querySelector({json.dumps(sel)}).hidden")

    async def store(self, ns):
        return json.loads(await self.ev(f"localStorage.getItem({json.dumps(ns)})||'{{}}'"))

    async def wait(self, js, t=15):
        end = time.time() + t
        while time.time() < end:
            if await self.ev(js):
                return True
            await asyncio.sleep(0.15)
        return False


async def fresh(b, keep_local=False, scheme="light"):
    await b.goto(f"http://127.0.0.1:{SPORT}/src/signin.html", 0.2)
    if keep_local:
        await b.ev("localStorage.removeItem('S')")
    else:
        await b.ev("localStorage.clear()")
    await b.viewport(480, 760, scheme=scheme)
    await b.goto(f"http://127.0.0.1:{SPORT}/src/signin.html", 0.6)


async def start(b, ident):
    await b.val("#server", API)
    await b.val("#identifier", ident)
    await b.click("#start")


def ring_numbers():
    return [d for d in http("GET", "/__fakephone")[1]["decisions"]]


async def main():
    srv = ThreadingHTTPServer(("127.0.0.1", SPORT), partial(SimpleHTTPRequestHandler, directory=EXT))
    srv.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    b = B(port=19700 + PORT % 200, extra_args=["--disable-web-security"])
    try:
        await b.open()
        await b.send("Log.enable")
        await b.send("Page.addScriptToEvaluateOnNewDocument", source=STUB)

        # 1. approve (uv=true) -> real API token stored, token works
        phone("approve", True)
        await fresh(b)
        check("form shown", await b.vis("#view-form") and await b.txt("#title") == "Sign in with your phone")
        await start(b, "alice@example.com")
        check("number shown (2 digits)", await b.wait("/^\\d\\d$/.test(document.getElementById('number').textContent)"), await b.txt("#number"))
        shown = await b.txt("#number")
        await b.shot(f"{OUT}/ext-real-1-waiting.png", full=False)
        check("signed in", await b.wait("document.getElementById('title').textContent==='Signed in'", 20), await b.txt("#msg"))
        dec = ring_numbers()
        check("the fake phone approved through the real device API", dec and dec[-1]["status"] == 200 and dec[-1]["body"] == {"status": "approved"}, dec[-1:])
        L = await b.store("L")
        tok1 = L.get("token", "")
        check("real token + token_id stored with the server", tok1.startswith("smsgw_") and L.get("token_id") and L.get("server") == API, L)
        s, j = http("GET", "/api/v1/devices", headers={"Authorization": "Bearer " + tok1})
        check("the token authenticates against the server", s == 200, (s, j))
        check("session secret cleared", "phoneSignin" not in await b.store("S"))
        check("tab closes itself", await b.wait("window.__closed>=1", 5))
        await b.shot(f"{OUT}/ext-real-2-done.png", full=False)

        # 2. sign in again while a token is stored: replaces_token revokes the old one
        await fresh(b, keep_local=True)
        await start(b, "alice@example.com")
        check("second sign-in", await b.wait("document.getElementById('title').textContent==='Signed in'", 20))
        tok2 = (await b.store("L")).get("token", "")
        check("new token differs", tok2.startswith("smsgw_") and tok2 != tok1)
        check("old token revoked (replaces_token)", http("GET", "/api/v1/devices", headers={"Authorization": "Bearer " + tok1})[0] == 401)
        check("new token works", http("GET", "/api/v1/devices", headers={"Authorization": "Bearer " + tok2})[0] == 200)

        # 3. options: Sign out -> DELETE /api/v1/tokens/current -> token revoked on the server
        await b.goto(f"http://127.0.0.1:{SPORT}/src/options.html", 0.8)
        await b.click("#signout")
        await asyncio.sleep(1.0)
        check("sign out clears the local token", "token" not in await b.store("L"), await b.store("L"))
        check("sign out revoked it on the server", http("GET", "/api/v1/devices", headers={"Authorization": "Bearer " + tok2})[0] == 401)

        # 4. wrong number tapped -> refused
        phone("wrong", True)
        await fresh(b)
        await start(b, "alice@example.com")
        check("wrong number -> 'not approved'", await b.wait("document.getElementById('title').textContent==='Sign-in not completed'", 20)
              and await b.txt("#msg") == "The sign-in was not approved.", await b.txt("#msg"))
        dec = ring_numbers()
        check("server answered the wrong number with denied", dec[-1]["body"] == {"status": "denied"}, dec[-1:])
        check("no token stored", "token" not in await b.store("L"))
        await b.shot(f"{OUT}/ext-real-3-refused.png", full=False)

        # 5. expiry (server clock) -> failed, Start again works
        phone("ignore")
        await fresh(b, scheme="dark")
        await start(b, "alice@example.com")
        await b.wait("/^\\d\\d$/.test(document.getElementById('number').textContent)")
        http("POST", "/__clock", {"advance": 125})
        check("server expiry -> 'expired' + Start again", await b.wait("!document.getElementById('view-failed').hidden", 15)
              and "expired" in (await b.txt("#msg")).lower(), await b.txt("#msg"))
        check("expiry forgot the secret", "phoneSignin" not in await b.store("S"))
        await b.shot(f"{OUT}/ext-real-4-expired-dark.png", full=False)
        await b.click("#restart")
        check("Start again shows the form", await b.vis("#view-form"))

        # 6. TOTP account approved with uv=false -> awaiting_code: wrong code refused, right code signs in
        phone("approve", False)
        await fresh(b)
        await start(b, "tina@example.com")
        check("code step shown", await b.wait("!document.getElementById('view-code').hidden", 20))
        sess = (await b.store("S")).get("phoneSignin") or {}
        s, j = http("GET", f"/api/v1/auth/phone/{sess.get('id')}/status", headers={"X-Login-Secret": sess.get("secret", "")})
        check("server status is awaiting_code", s == 200 and j["status"] == "awaiting_code", j)
        check("lost-authenticator offer hidden (server cannot send email)", not await b.vis("#lost"))
        await b.val("#code", "000000")
        await b.click("#code-submit")
        check("wrong code stays on the step", await b.wait("document.getElementById('code').getAttribute('aria-invalid')==='true'", 6)
              and await b.vis("#view-code"), await b.txt("#msg"))
        await b.shot(f"{OUT}/ext-real-5-totp.png", full=False)
        code = http("GET", "/__totp")[1]["code"]
        await b.val("#code", code)
        await b.click("#code-submit")
        check("right code signs in", await b.wait("document.getElementById('title').textContent==='Signed in'", 10), await b.txt("#msg"))
        tok3 = (await b.store("L")).get("token", "")
        check("token after TOTP works", http("GET", "/api/v1/devices", headers={"Authorization": "Bearer " + tok3})[0] == 200)

        # 7. cancel -> the server request is cancelled
        phone("ignore")
        await fresh(b)
        await start(b, "tina@example.com")
        await b.wait("/^\\d\\d$/.test(document.getElementById('number').textContent)")
        sess = (await b.store("S")).get("phoneSignin") or {}
        await b.click("#cancel")
        await asyncio.sleep(0.8)
        check("cancel -> failed view 'cancelled'", await b.vis("#view-failed") and "cancelled" in await b.txt("#msg"), await b.txt("#msg"))
        s, j = http("GET", f"/api/v1/auth/phone/{sess.get('id')}/status", headers={"X-Login-Secret": sess.get("secret", "")})
        check("server status is cancelled", s == 200 and j["status"] == "cancelled", j)

        errs = []
        for e in b.events:
            if e.get("method") == "Runtime.exceptionThrown":
                errs.append(str(e["params"]["exceptionDetails"])[:200])
            if e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] == "error":
                errs.append(str(e["params"].get("args"))[:200])
            if e.get("method") == "Log.entryAdded" and e["params"]["entry"].get("level") == "error" \
                    and e["params"]["entry"].get("source") != "network":
                errs.append(e["params"]["entry"].get("text", "")[:200])
        check("no console errors or exceptions", not errs, errs[:3])
    finally:
        b.close()
        srv.shutdown()
    print("FAILS:", FAILS)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
