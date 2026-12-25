"""Phone sign-in headless Chromium checks (against a fresh servepa.py): tabs + keyboard, enabling in admin settings, start ->
number shown -> the fake phone approves -> signed in (session + csrf), wrong number refused, timeout -> Start again, a TOTP
account approved with uv=false asks for the code, no console errors, no horizontal scroll.
Usage: verifypa.py PORT wide|narrow   (wide = 1280 light, narrow = 375 dark)"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from cdp import Browser

PORT = int(sys.argv[1]); MODE = sys.argv[2]
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []
W, H, SCHEME = (1280, 900, "light") if MODE == "wide" else (375, 812, "dark")


def check(label, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"  [{extra}]" if extra != "" else ""))
    if not cond:
        FAILS.append(label)


def js(o):
    return json.dumps(o)


class B(Browser):
    async def until(self, expr, timeout=10.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if await self.ev(expr):
                    return True
            except RuntimeError:
                pass
            await asyncio.sleep(0.15)
        return False

    async def click(self, sel, wait=0.4):
        r = await self.ev("(()=>{const e=document.querySelector(%s);if(!e)return null;e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % js(sel))
        assert r, sel
        x, y = r
        for t in ("mousePressed", "mouseReleased"):
            await self.send("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(wait)

    async def typein(self, sel, text):
        await self.ev("(()=>{const e=document.querySelector(%s);e.focus();e.value=%s;e.dispatchEvent(new Event('input',{bubbles:true}));return 1})()" % (js(sel), js(text)))

    async def post(self, path, body):
        return await self.ev("(async()=>{const r=await fetch(%s,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(%s)});return r.status})()" % (js(path), js(body)))

    async def get(self, path):
        return await self.ev("(async()=>{const r=await fetch(%s);return {s:r.status,j:await r.json().catch(()=>null)}})()" % js(path))

    def errors(self):
        out = []
        for e in self.events:
            if e.get("method") == "Runtime.exceptionThrown":
                out.append(str(e["params"]["exceptionDetails"].get("exception", {}).get("description", ""))[:200])
            if e.get("method") == "Runtime.consoleAPICalled" and e["params"].get("type") == "error":
                out.append(str(e["params"].get("args"))[:200])
            # an expected HTTP status (the 401 of a wrong TOTP code) is logged by the network layer: not a page error
            if e.get("method") == "Log.entryAdded" and e["params"]["entry"].get("level") == "error" \
                    and e["params"]["entry"].get("source") != "network":
                out.append(e["params"]["entry"].get("text", "")[:200])
        return out

    async def no_hscroll(self, label):
        sw = await self.ev("document.documentElement.scrollWidth")
        iw = await self.ev("window.innerWidth")
        check(f"{label}: no horizontal scroll", sw <= iw, f"{sw} > {iw}" if sw > iw else "")


async def logout(b):
    st = await b.ev("(async()=>{const c=await fetch('/api/v1/auth/csrf');if(c.status!==200)return c.status;const t=(await c.json()).csrf_token;"
                    "const r=await fetch('/api/v1/auth/logout',{method:'POST',headers:{'X-CSRF-Token':t}});return r.status})()")
    check("logout", st in (200, 401), st)


async def phone_start(b, ident):
    await b.goto(BASE + "/login", 1.0)
    await b.until("!document.getElementById('panel-phone').hidden")
    await b.typein("#phone-form input[name=identifier]", ident)
    await b.click("#phone-submit")


async def main():
    b = B(port=19400 + PORT % 500)
    await b.open()
    await b.send("Log.enable")
    await b.viewport(W, H, SCHEME, mobile=MODE == "narrow")
    tag = MODE

    # 1. disabled: the login page is as before (no tabs)
    await b.goto(BASE + "/login", 1.0)
    check("disabled: no tablist shown", await b.ev("!document.getElementById('login-tabs')"))
    check("disabled: password form visible", await b.ev("!!document.getElementById('login-form').offsetParent"))
    await b.shot(f"{SHOTS}/{tag}-1-login-disabled.png")

    # 2. admin enables phone sign-in in Settings > Authentication, step 6
    check("admin login", await b.post("/api/v1/auth/login", {"username": "boss", "password": "correct horse battery"}) == 200)
    await b.goto(BASE + "/admin/auth#step-6", 1.5)
    await b.until("document.getElementById('phone-status').textContent==='off'")
    check("step 6 visible", await b.ev("!!document.getElementById('phone-signin-form').offsetParent"))
    check("counts shown (4 numbers)", await b.ev("['pc-email','pc-mobile','pc-sim','pc-approving'].every(i=>/^\\d+$/.test(document.getElementById(i).textContent))"))
    check("approving count is 2", await b.ev("document.getElementById('pc-approving').textContent==='2'"))
    await b.click("#phone-signin-form input[name=phone_signin_enabled]")
    await b.click("#phone-signin-save", 1.0)
    check("saved: status on", await b.until("document.getElementById('phone-status').textContent==='on'"))
    r = await b.get("/api/v1/admin/auth")
    check("API says enabled", r["j"]["phone_signin_enabled"] is True)
    await b.no_hscroll("admin auth")
    await b.ev("document.getElementById('step-6').scrollIntoView()")
    await b.shot(f"{SHOTS}/{tag}-2-admin-step6.png", full=False)
    await logout(b)

    # 3. login page: Phone tab default, Password tab holds the form; keyboard model
    await b.goto(BASE + "/login", 1.0)
    check("tablist visible", await b.ev("!document.getElementById('login-tabs').hidden"))
    check("Phone selected by default", await b.ev("document.getElementById('tab-phone').getAttribute('aria-selected')==='true'"))
    check("password panel hidden", await b.ev("document.getElementById('panel-password').hidden"))
    check("password panel holds the login + TOTP forms", await b.ev("!!document.querySelector('#panel-password #login-form') && !!document.querySelector('#panel-password #totp-form')"))
    check("roving tabindex", await b.ev("document.getElementById('tab-phone').tabIndex===0 && document.getElementById('tab-password').tabIndex===-1"))
    tab_h = await b.ev("document.getElementById('tab-phone').getBoundingClientRect().height")
    check("tabs >= 44 px high", tab_h >= 44, tab_h)
    await b.no_hscroll("login phone tab")
    await b.shot(f"{SHOTS}/{tag}-3-login-phone-tab.png")
    await b.ev("document.getElementById('tab-phone').focus()")
    await b.key("ArrowRight", "ArrowRight", 39)
    await asyncio.sleep(0.3)
    check("ArrowRight selects + focuses Password", await b.ev("document.activeElement.id==='tab-password' && document.getElementById('tab-password').getAttribute('aria-selected')==='true' && !document.getElementById('panel-password').hidden"))
    await b.shot(f"{SHOTS}/{tag}-4-login-password-tab.png")
    await b.key("Home", "Home", 36)
    await asyncio.sleep(0.3)
    check("Home goes back to Phone", await b.ev("document.activeElement.id==='tab-phone' && !document.getElementById('panel-phone').hidden"))
    await b.click("#tab-password")
    check("click focuses the panel's first field", await b.ev("document.activeElement.name==='username'"))

    # 4. start -> number -> fake phone approves -> signed in
    await b.post("/__fakephone", {"mode": "ignore", "uv": True})
    await phone_start(b, "alice@example.com")
    check("waiting panel shown", await b.until("!document.getElementById('phone-wait').hidden"))
    num = await b.ev("document.getElementById('match-number').textContent")
    check("2-digit number shown", len(num) == 2 and num.isdigit(), num)
    check("number aria-label", await b.ev("document.getElementById('match-number').getAttribute('aria-label')") == f"Number to match: {num}")
    check("focus on 'Sign-in pending'", await b.ev("document.activeElement.id==='phone-wait-title'"))
    check("countdown", await b.until("/^Expires in [12]:\\d\\d$/.test(document.getElementById('phone-countdown').textContent)"))
    check("resend cooldown shown", await b.ev("/^Resend in \\d+ s$/.test(document.getElementById('phone-resend-in').textContent) && document.getElementById('phone-resend').disabled"))
    fs = await b.ev("parseFloat(getComputedStyle(document.getElementById('match-number')).fontSize)")
    check("number is large", fs >= 48, fs)
    await b.no_hscroll("waiting")
    await b.shot(f"{SHOTS}/{tag}-5-waiting.png")
    await b.post("/__fakephone", {"mode": "approve", "uv": True})
    # the fake phone ignored the first ring: use Cancel and start again with approval on
    await b.click("#phone-cancel", 0.8)
    check("cancel returns to the form", await b.ev("!document.getElementById('phone-form').hidden"))
    await phone_start(b, "alice@example.com")
    check("approved -> lands on /", await b.until("location.pathname==='/'", 15))
    r = await b.get("/api/v1/auth/csrf")
    check("session + csrf", r["s"] == 200 and bool(r["j"]["csrf_token"]))
    await logout(b)

    # 5. wrong number -> refused
    await b.post("/__fakephone", {"mode": "wrong", "uv": True})
    await phone_start(b, "alice@example.com")
    check("refused message", await b.until("document.getElementById('phone-result-text').textContent==='The sign-in was refused on your phone.'", 15))
    check("Start again offered", await b.ev("!document.getElementById('phone-result').hidden"))
    await b.shot(f"{SHOTS}/{tag}-6-refused.png")

    # 6. timeout -> Start again -> works
    await b.post("/__fakephone", {"mode": "ignore", "uv": True})
    await phone_start(b, "alice@example.com")
    await b.until("!document.getElementById('phone-wait').hidden")
    await b.post("/__clock", {"advance": 125})
    check("expired message", await b.until("document.getElementById('phone-result-text').textContent==='The request expired. Start again.'", 10))
    await b.shot(f"{SHOTS}/{tag}-7-expired.png")
    await b.click("#phone-retry")
    check("Start again shows the form", await b.ev("!document.getElementById('phone-form').hidden && document.activeElement.name==='identifier'"))
    await b.post("/__fakephone", {"mode": "approve", "uv": True})
    await b.click("#phone-submit")
    check("restart signs in", await b.until("location.pathname==='/'", 15))
    await logout(b)

    # 7. TOTP account approved with uv=false asks for the code
    await b.post("/__fakephone", {"mode": "approve", "uv": False})
    await phone_start(b, "tina@example.com")
    check("TOTP step shown", await b.until("!document.getElementById('phone-totp-form').hidden", 15))
    check("focus on the code field", await b.ev("document.activeElement.name==='code'"))
    await b.no_hscroll("totp step")
    await b.shot(f"{SHOTS}/{tag}-8-totp-step.png")
    await b.typein("#phone-totp-form input[name=code]", "000000")
    await b.click("#phone-totp-verify", 1.0)
    check("wrong code flashes", await b.until("/Code not accepted/.test(document.getElementById('flash').textContent)"))
    code = (await b.get("/__totp"))["j"]["code"]
    await b.typein("#phone-totp-form input[name=code]", code)
    await b.click("#phone-totp-verify")
    check("code completes the sign-in", await b.until("location.pathname==='/'", 10))
    await logout(b)

    # 8. account security card
    check("alice login", await b.post("/api/v1/auth/login", {"username": "alice", "password": "correct horse battery"}) == 200)
    await b.goto(BASE + "/account/security", 1.5)
    check("phone card shown", await b.until("document.getElementById('mobile-current').textContent==='none'"))
    check("approving phone listed", await b.ev("document.getElementById('approving-list').textContent.includes(\"Alice's Pixel\")"))
    await b.typein("#mobile-form input[name=mobile]", "0412 345 678")
    await b.typein("#mobile-form input[name=password]", "correct horse battery")
    await b.click("#mobile-save", 1.0)
    check("mobile saved", await b.until("document.getElementById('mobile-current').textContent==='+61412345678'"))
    await b.no_hscroll("security")
    await b.ev("document.getElementById('phone-card').scrollIntoView()")
    await b.shot(f"{SHOTS}/{tag}-9-security-card.png", full=False)

    errs = b.errors()
    check("no console errors", errs == [], errs)
    b.close()


asyncio.run(main())
print("FAILS:", FAILS)
sys.exit(1 if FAILS else 0)
