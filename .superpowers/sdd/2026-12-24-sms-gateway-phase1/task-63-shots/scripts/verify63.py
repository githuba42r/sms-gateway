"""Task 63 headless Chromium checks against serve63.py (PORT 18163): the green message on the Devices page has a close button,
fades by itself, pauses on hover. Short durations via SG.toast.setDuration, plus ONE real 15 s run. Exit 1 on a failed check."""
import asyncio, os, sys, json, time
sys.path.insert(0, os.path.dirname(__file__))
from cdp import Browser
LOGIN = "(async()=>{const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'alice',password:'correct horse battery'})});return r.status})()"
SHOTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "http://127.0.0.1:18163"
FAILS = []
def check(label, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"  [{extra}]" if extra != "" else ""))
    if not cond: FAILS.append(label)

class B(Browser):
    async def pos(self, sel):
        r = await self.ev("(()=>{const e=document.querySelector(%s);if(!e)return null;e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % json.dumps(sel))
        assert r, sel
        return r
    async def mouse(self, x, y, click=True, wait=0.3):
        await self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        if click:
            for t in ("mousePressed", "mouseReleased"):
                await self.send("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(wait)
    async def click(self, sel, wait=0.3):
        r = await self.pos(sel); await self.mouse(r[0], r[1], True, wait)
    async def until(self, expr, timeout=6.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if await self.ev(expr): return True
            await asyncio.sleep(0.05)
        return False
    def errors(self):
        out = []
        for e in self.events:
            if e.get("method") == "Runtime.exceptionThrown": out.append(str(e["params"]["exceptionDetails"])[:200])
            if e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] in ("error", "warning"): out.append(str(e["params"]["args"])[:200])
        return out

MSG = "document.querySelector('#flash .flash.ok')"
RESYNC = "#devices button[aria-label^='Resync']"
async def trigger(b):
    await b.click(RESYNC, 0.5)

async def run(w, h, scheme, tag, real):
    b = B(port=19300 + (1 if scheme == "dark" else 0)); await b.open()
    try:
        await b.viewport(w, h, scheme, mobile=(w < 500))
        await b.goto(BASE + "/login"); await b.ev(LOGIN)
        await b.goto(BASE + "/devices", 1.5)
        await b.ev("SG.toast.setDuration(2500)")
        await trigger(b)
        check(f"{tag}: green message shown", await b.ev(f"!!{MSG}"))
        btn = await b.ev(f"(()=>{{const x={MSG}&&{MSG}.querySelector('button.toast-close');return x?{{n:x.getAttribute('aria-label'),t:x.title,txt:x.textContent.trim(),use:!!x.querySelector('use[href=\"#i-x\"]'),tab:x.tabIndex}}:null}})()")
        check(f"{tag}: close button with name, tooltip, x icon, focusable, no text", btn and btn["n"] == "Dismiss message" and btn["t"] == "Dismiss message" and btn["use"] and btn["tab"] == 0 and btn["txt"] == "", btn)
        check(f"{tag}: live region intact", await b.ev("(()=>{const f=document.getElementById('flash');return f.getAttribute('role')==='status'&&f.getAttribute('aria-live')==='polite'})()"))
        await b.shot(f"{SHOTS}/{tag}-shown.png", full=False)
        # layout: dismiss by the x; the message disappears at once
        h0 = await b.ev(f"{MSG}.getBoundingClientRect().height"); top0 = await b.ev("document.querySelector('main, .page, h1').getBoundingClientRect().top")
        await b.click(f"#flash .toast-close", 0.1)
        check(f"{tag}: x removes it immediately", await b.ev(f"!{MSG}") and await b.ev("document.querySelector('#flash').children.length===0"))
        top1 = await b.ev("document.querySelector('main, .page, h1').getBoundingClientRect().top")
        check(f"{tag}: content moved by no more than the message height", abs(top0 - top1) <= h0 + 2, (h0, top0, top1))
        # fades by itself (2.5 s) and disappears
        await trigger(b)
        t0 = time.monotonic()
        faded = await b.until(f"(()=>{{const m={MSG};return !!m&&m.classList.contains('toast-leaving')}})()", 5)
        op = await b.ev(f"(()=>{{const m={MSG};return m?parseFloat(getComputedStyle(m).opacity):null}})()")
        check(f"{tag}: fades after the duration", faded, round(time.monotonic() - t0, 2))
        gone = await b.until(f"!{MSG}", 3)
        check(f"{tag}: removed by itself after the fade", gone, round(time.monotonic() - t0, 2))
        # hover pauses
        await b.ev("SG.toast.setDuration(1200)")
        await trigger(b)
        r = await b.pos("#flash .flash.ok"); await b.mouse(r[0] - 20, r[1], click=False, wait=0.1)
        await asyncio.sleep(2.2)
        check(f"{tag}: hover holds the message past the duration", await b.ev(f"!!{MSG}&&!{MSG}.classList.contains('toast-leaving')"))
        await b.mouse(5, 700, click=False, wait=0.1)
        check(f"{tag}: gone after the pointer leaves + duration", await b.until(f"!{MSG}", 4))
        # a newer message replaces the older one and the old timer cannot clear it
        await b.ev("SG.toast.setDuration(1500)"); await b.ev("SG.flash('first','ok')"); await asyncio.sleep(1.0); await b.ev("SG.flash('second','ok')")
        await asyncio.sleep(0.9)
        check(f"{tag}: newer message not cleared by the old timer", await b.ev(f"!!{MSG}&&{MSG}.textContent==='second'"))
        # keyboard: focus the x then Enter dismisses
        await b.ev("SG.flash('third','ok')"); await b.ev(f"{MSG}.querySelector('button').focus()")
        await asyncio.sleep(1.8)
        check(f"{tag}: keyboard focus inside holds it", await b.ev(f"!!{MSG}"))
        for t in ("keyDown", "keyUp"): await b.send("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
        await asyncio.sleep(0.2)
        check(f"{tag}: Enter on the x dismisses", await b.ev(f"!{MSG}"))
        # errors stay (no auto dismiss, no x)
        await b.ev("SG.flash('boom')"); await asyncio.sleep(0.2)
        check(f"{tag}: error message untouched", await b.ev("(()=>{const e=document.querySelector('#flash .flash.error');return !!e&&!e.querySelector('button')})()"))
        check(f"{tag}: no horizontal scroll", not await b.ev("document.documentElement.scrollWidth > document.documentElement.clientWidth"))
        if real:
            await b.ev("SG.toast.setDuration(0)")
            check("real duration is 15000", await b.ev("SG.toast.duration()") == 15000)
            await trigger(b); t0 = time.monotonic()
            await asyncio.sleep(14.0)
            check("real: still shown at 14 s", await b.ev(f"!!{MSG}&&!{MSG}.classList.contains('toast-leaving')"))
            f = await b.until(f"(()=>{{const m={MSG};return !m||m.classList.contains('toast-leaving')}})()", 3)
            t_fade = time.monotonic() - t0
            check("real: starts fading at ~15 s", f and 14.5 < t_fade < 16.2, round(t_fade, 2))
            g = await b.until(f"!{MSG}", 3); t_gone = time.monotonic() - t0
            check("real: removed ~0.4 s later", g and 0.2 < t_gone - t_fade < 1.2 + 0.5 and t_gone < 17, round(t_gone, 2))
        errs = [e for e in b.errors()]
        check(f"{tag}: no console errors", not errs, errs[:3])
    finally:
        b.close()

async def main():
    await run(1280, 800, "light", "light1280", True)
    await run(375, 700, "dark", "dark375", False)
    print("FAILED:" if FAILS else "ALL OK", FAILS)
    sys.exit(1 if FAILS else 0)
asyncio.run(main())
