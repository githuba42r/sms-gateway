"""Task 67 headless Chromium regression checks (against serve67.py): H1 (switching conversations), H2 (second contact's composer),
H3 (Escape / close / Delete confirm keep the draft; explicit Discard clears it), staged-upload expiry, the multi-recipient send.
Usage: verify67.py PORT wide|narrow  (run against a fresh serve67.py each time)"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from cdp import Browser

PORT = int(sys.argv[1]); MODE = sys.argv[2]
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(SHOTS, "fixtures")
LOGIN = "(async()=>{const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'alice',password:'correct horse battery'})});return r.status})()"
FAILS = []
ANN, ANN2, BOB = "+61412345678", "+61455555555", "+61433333333"
CHIPS = "document.querySelectorAll('#mms-chips .chip').length"
READY = "document.querySelectorAll('#mms-chips .chip.ready').length"
TEXT = "document.getElementById('text').value"


def check(label, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"  [{extra}]" if extra != "" else ""))
    if not cond:
        FAILS.append(label)


class B(Browser):
    async def pos(self, sel):
        r = await self.ev("(()=>{const e=document.querySelector(%s);if(!e)return null;e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % json.dumps(sel))
        assert r, sel
        return r

    async def click(self, sel, wait=0.5):
        if MODE == "narrow" and sel.startswith("#cb-list"):
            await self.ev("document.querySelector(%s).click()" % json.dumps(sel)); await asyncio.sleep(wait); return
        x, y = await self.pos(sel)
        await self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        for t in ("mousePressed", "mouseReleased"):
            await self.send("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(wait)

    async def until(self, expr, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if await self.ev(expr):
                    return True
            except RuntimeError:
                pass
            await asyncio.sleep(0.15)
        return False

    async def drop(self, sel, paths, wait=0.4):
        x, y = await self.pos(sel)
        data = {"items": [], "files": paths, "dragOperationsMask": 1}
        for t in ("dragEnter", "dragOver"):
            await self.send("Input.dispatchDragEvent", type=t, x=x, y=y, data=data)
            await asyncio.sleep(0.15)
        await self.send("Input.dispatchDragEvent", type="drop", x=x, y=y, data=data)
        await asyncio.sleep(wait)

    async def key(self, k, code=None, vk=0, wait=0.3):
        for t in ("keyDown", "keyUp"):
            await self.send("Input.dispatchKeyEvent", type=t, key=k, code=code or k, windowsVirtualKeyCode=vk)
        await asyncio.sleep(wait)

    async def type_text(self, text):
        await self.ev("(()=>{const t=document.getElementById('text');t.focus();t.value=%s;t.dispatchEvent(new Event('input',{bubbles:true}));return 1})()" % json.dumps(text))

    async def pick_device(self, name):
        await self.ev("(()=>{const s=document.getElementById('device');const o=[...s.options].find(x=>x.textContent.startsWith(%s));s.value=o.value;s.dispatchEvent(new Event('change',{bubbles:true}));return 1})()" % json.dumps(name))
        await asyncio.sleep(0.4)

    async def jobs(self, n=8):
        return await self.ev("(async()=>{const r=await (await fetch('/api/v1/messages?order=desc&limit=%d')).json();return r.messages})()" % n)

    def errors(self):
        out = []
        for e in self.events:
            if e.get("method") == "Runtime.exceptionThrown":
                out.append(str(e["params"]["exceptionDetails"].get("exception", {}).get("description", ""))[:200])
            if e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] in ("error", "warning"):
                out.append(str(e["params"]["args"])[:200])
            if e.get("method") == "Log.entryAdded" and e["params"]["entry"]["level"] == "error" and not e["params"]["entry"].get("url", "").endswith("/favicon.ico"):
                out.append(e["params"]["entry"]["text"])
        return out


async def to_list(b):
    """At 375 px the thread covers the list: go back to the list first, as a user must (the draft is parked by show())."""
    if MODE == "narrow" and await b.ev("document.getElementById('convs').getAttribute('data-view')") == "thread":
        await b.click("#conv-back", 0.8)


async def conv(b, num, wait):
    await to_list(b)
    await b.click(f'a.conv-item[data-number="{num}"]', wait)


async def h1_short(b, tag):
    print(f"-- H1 conversations ({tag})")
    await b.goto(BASE + "/conversation/%2B61412345678", 2.0)
    await b.pick_device("Pixel 8")
    await b.drop("#conv-pane", [f"{FIX}/beach.jpg"])
    check("H1: file staged for Ann", await b.until(READY + " === 1", 15))
    await b.type_text("for Ann only")
    await b.click("#mms-subject-btn", 0.3)
    await b.ev("(()=>{const s=document.getElementById('mms-subject');s.value='Ann subject';s.dispatchEvent(new Event('input',{bubbles:true}));return 1})()")
    await b.shot(f"{SHOTS}/{tag}-h1-ann-draft.png", full=False)
    await conv(b, BOB, 1.2)
    peer = await b.ev("document.getElementById('peer').textContent")
    check("H1: switched to Bob", "Bob" in peer, peer)
    check("H1: Bob has no chips, no text, no subject", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "" and await b.ev("document.getElementById('mms-subject-row').hidden"),
          [await b.ev(CHIPS), await b.ev(TEXT)])
    check("H1: Bob's button is plain Send", "MMS" not in (await b.ev("document.getElementById('send-btn').getAttribute('aria-label')||''")), await b.ev("document.getElementById('send-btn').getAttribute('aria-label')"))
    await b.shot(f"{SHOTS}/{tag}-h1-bob-clean.png", full=False)
    # a text message to Bob goes to Bob alone, without Ann's file
    await b.type_text("hi bob")
    await b.click("#send-btn", 1.5)
    js = await b.jobs()
    bobj = [j for j in js if j.get("body") == "hi bob"]
    check("H1: Bob's message went to Bob as plain SMS", bool(bobj) and BOB[-6:] in json.dumps(bobj[0].get("to", "")) + json.dumps(bobj[0]) and bobj[0].get("kind") != "mms", bobj[:1])
    check("H1: no message with Ann's text exists yet", not [j for j in js if j.get("body") == "for Ann only"])
    # back to Ann: the draft is still there
    await conv(b, ANN, 1.2)
    check("H1: Ann's draft restored (chip, text, subject)", await b.ev(READY) == 1 and await b.ev(TEXT) == "for Ann only"
          and await b.ev("document.getElementById('mms-subject').value") == "Ann subject", [await b.ev(CHIPS), await b.ev(TEXT)])
    await b.shot(f"{SHOTS}/{tag}-h1-ann-restored.png", full=False)
    # a row drop on Bob starts from an empty draft for Bob, Ann's stays
    await to_list(b)
    await b.drop(f'a.conv-item[data-number="{BOB}"]', [f"{FIX}/noise.png"])
    check("H1: row drop opened Bob with only the dropped file", await b.until(CHIPS + " === 1") and "Bob" in await b.ev("document.getElementById('peer').textContent") and await b.ev(TEXT) == "")
    await b.until(READY + " === 1", 15)
    await conv(b, ANN, 1.2)
    check("H1: after the row drop Ann still has her one file and text", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "for Ann only")
    # submit-time guard: a composer addressed elsewhere refuses to send
    n0 = len(await b.jobs(20))
    await b.ev("window.SGMms.setTo('+61999999999')")
    await b.click("#send-btn", 0.8)
    flash = await b.ev("document.getElementById('flash').textContent")
    check("H1: send refused when the composer is addressed to another number", "another recipient" in flash and len(await b.jobs(20)) == n0, flash)
    await b.ev("window.SGMms.setTo(%s)" % json.dumps(ANN))
    # Ann's send goes to Ann with her file; Bob's (just sent) is untouched
    await b.click("#send-btn", 2.0)
    js = await b.jobs()
    annj = [j for j in js if j.get("body") == "for Ann only"]
    check("H1: Ann's MMS went to Ann with her attachment", bool(annj) and annj[0].get("kind") == "mms" and ANN[-6:] in json.dumps(annj[0]), annj[:1])
    check("H1: composer cleared after Ann's send", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "")
    # text-only drafts are per conversation too
    await conv(b, BOB, 1.0)
    await b.type_text("bob draft")
    await conv(b, ANN, 1.0)
    await conv(b, BOB, 1.0)
    check("H1: Bob's typed text restored on return", await b.ev(TEXT) == "bob draft", await b.ev(TEXT))
    await b.ev("document.getElementById('text').value='';1")


async def run_expiry(b, tag):
    """Expiry: a restored draft whose staged file is gone server-side. The id of a staged chip is read through an XHR spy."""
    print(f"-- expiry ({tag})")
    await b.goto(BASE + "/conversation/%2B61412345678", 2.0)
    await b.pick_device("Pixel 8")
    await b.ev("""window.__ids=[];(function(){const o=XMLHttpRequest.prototype.send;XMLHttpRequest.prototype.send=function(){this.addEventListener('load',()=>{try{const d=JSON.parse(this.responseText);if(d&&d.id&&this.status===201)window.__ids.push(d.id)}catch(e){}});return o.apply(this,arguments)}})();1""")
    await b.drop("#conv-pane", [f"{FIX}/noise.png"]); await b.until(READY + " === 1", 15)
    await b.drop("#conv-pane", [f"{FIX}/beach.jpg"]); await b.until(READY + " === 2", 15)
    await asyncio.sleep(1.0)
    ids = await b.ev("window.__ids")
    chip_ids = ids[:1] if ids else []
    check("expiry: staged ids captured", len(ids) >= 2, ids)
    await conv(b, BOB, 1.0)
    # the first upload dies on the server while the draft is parked
    st = await b.ev("(async()=>{const t=(await (await fetch('/api/v1/auth/csrf')).json()).csrf_token;const r=await fetch('/api/v1/attachments/%s',{method:'DELETE',headers:{'X-CSRF-Token':t}});return r.status})()" % chip_ids[0])
    check("expiry: staged file removed behind the page's back", st == 200, st)
    await conv(b, ANN, 1.0)
    names0 = await b.ev("[...document.querySelectorAll('#mms-chips .chip-name')].map(e=>e.textContent)")
    check("expiry: both chips restored (page cannot know yet)", len(names0) == 2, names0)
    await b.type_text("expiry test")
    await b.click("#send-btn", 2.0)
    flash = await b.ev("document.getElementById('flash').textContent + ' ' + document.getElementById('mms-live').textContent")
    check("expiry: clear error shown", "expired" in flash and "Attach it again" in flash, flash)
    names1 = await b.ev("[...document.querySelectorAll('#mms-chips .chip-name')].map(e=>e.textContent)")
    check("expiry: only the expired chip dropped, the other kept", len(names1) == 1 and names1[0] in names0, [names0, names1])
    check("expiry: text kept", await b.ev(TEXT) == "expiry test")
    await b.shot(f"{SHOTS}/{tag}-expiry.png", full=False)
    await b.ev("window.SGMms.discard();document.getElementById('text').value='';1")


async def contacts(b, tag):
    print(f"-- H2/H3 contacts ({tag})")
    await b.goto(BASE + "/contacts", 1.8)
    await b.until("document.querySelectorAll('#cb-list .cb-row').length===2")
    ROW = lambda i, cls: f"#cb-list li.cb-row:nth-child({i}) {cls}"
    names = await b.ev("[...document.querySelectorAll('#cb-list .cb-name')].map(e=>e.textContent)")
    a, bo = (1, 2) if names[0].startswith("Ann") else (2, 1)
    open_ = lambda i: b.click(ROW(i, ".cb-attach"), 0.9)
    await open_(a)
    await b.pick_device("Pixel 8")
    await b.drop("#cp-panel", [f"{FIX}/beach.jpg"])
    check("H2: file staged in Ann's composer", await b.until(READY + " === 1", 15))
    await b.type_text("for first contact")
    await b.ev("(()=>{const s=document.getElementById('cp-number');s.value=%s;s.dispatchEvent(new Event('change',{bubbles:true}));return 1})()" % json.dumps(ANN2))
    await b.shot(f"{SHOTS}/{tag}-h2-ann.png", full=False)
    await open_(bo)
    check("H2: composer is for Bob", "Bob" in await b.ev("document.getElementById('cp-name').textContent"))
    check("H2: Bob's composer has no files or text", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "", [await b.ev(CHIPS), await b.ev(TEXT)])
    check("H2: number choice reset (Bob's number)", await b.ev("document.getElementById('cp-number').value") == BOB)
    await b.shot(f"{SHOTS}/{tag}-h2-bob-clean.png", full=False)
    # H3: Escape keeps the draft
    await b.drop("#cp-panel", [f"{FIX}/noise.png"]); await b.until(READY + " === 1", 15)
    await b.type_text("bob text")
    await b.key("Escape", "Escape", 27)
    check("H3: Escape hides the composer", await b.ev("document.getElementById('cp-panel').hidden"))
    await open_(bo)
    check("H3: Bob's draft back after Escape (file + text)", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "bob text", [await b.ev(CHIPS), await b.ev(TEXT)])
    await b.click("#cp-close", 0.5)
    check("H3: close button hides it", await b.ev("document.getElementById('cp-panel').hidden"))
    await open_(bo)
    check("H3: draft kept after the close button", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "bob text")
    # H3: a Delete confirm does not discard
    await b.click(ROW(bo, 'button[aria-label^="Delete"]'), 0.8)
    check("H3: delete confirm open, composer hidden", not await b.ev("document.getElementById('cb-delete-panel').hidden") and await b.ev("document.getElementById('cp-panel').hidden"))
    await b.shot(f"{SHOTS}/{tag}-h3-delete-open.png", full=False)
    await b.click("#cb-delete-cancel", 0.5)
    await open_(bo)
    check("H3: draft intact after cancelling Delete", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "bob text", [await b.ev(CHIPS), await b.ev(TEXT)])
    # Ann's draft is separate and was kept, including the chosen number
    await open_(a)
    check("H2: Ann's draft back (file, text, number)", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "for first contact" and await b.ev("document.getElementById('cp-number').value") == ANN2,
          [await b.ev(CHIPS), await b.ev(TEXT)])
    # explicit discard
    lab = await b.ev("document.getElementById('cp-discard').getAttribute('aria-label')")
    check("H3: Discard control has its own accessible name and is icon-only", lab == "Discard this message and its attached files" and not (await b.ev("document.getElementById('cp-discard').textContent.trim()")), lab)
    await b.shot(f"{SHOTS}/{tag}-h3-discard-control.png", full=False)
    await b.click("#cp-discard", 0.6)
    check("H3: Discard hides the composer", await b.ev("document.getElementById('cp-panel').hidden"))
    await open_(a)
    check("H3: Ann's draft gone after explicit Discard", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "")
    await b.key("Escape", "Escape", 27)
    await open_(bo)
    check("H3: Bob's draft still there", await b.ev(CHIPS) == 1 and await b.ev(TEXT) == "bob text")
    # send clears only its own draft; the contact's staged files go with a deleted contact
    await b.click("#send-btn", 2.0)
    js = await b.jobs()
    bj = [j for j in js if j.get("body") == "bob text"]
    check("H2: Bob's send went to Bob with his file", bool(bj) and bj[0].get("kind") == "mms" and BOB[-6:] in json.dumps(bj[0]), bj[:1])
    check("H2: composer closes on a successful send", await b.until("document.getElementById('cp-panel').hidden"))
    await open_(bo)
    check("H2: Bob's draft cleared after send", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "")
    # deleting a contact drops its draft and releases the staged file
    await b.ev("""window.__ids=[];(function(){const o=XMLHttpRequest.prototype.send;XMLHttpRequest.prototype.send=function(){this.addEventListener('load',()=>{try{const d=JSON.parse(this.responseText);if(d&&d.id&&this.status===201)window.__ids.push(d.id)}catch(e){}});return o.apply(this,arguments)}})();1""")
    await b.drop("#cp-panel", [f"{FIX}/doc.pdf"]); await asyncio.sleep(0.2)
    await b.drop("#cp-panel", [f"{FIX}/noise.png"]); await b.until(READY + " === 1", 15)
    await b.key("Escape", "Escape", 27)
    await b.click(ROW(bo, 'button[aria-label^="Delete"]'), 0.8)
    await b.click("#cb-delete-confirm", 1.5)
    check("H3: contact deleted", await b.ev("document.querySelectorAll('#cb-list .cb-row').length") == 1)
    ids = await b.ev("window.__ids")
    codes = [await b.ev("fetch('/api/v1/attachments/%s').then(r=>r.status)" % i) for i in ids]
    check("H3: deleting the contact released its staged uploads on the server", bool(ids) and all(c == 404 for c in codes), [ids, codes])


async def messages(b, tag):
    print(f"-- Messages page ({tag})")
    await b.goto(BASE + "/", 1.5)
    await b.pick_device("Pixel 8")
    for n in (ANN, BOB):
        await b.click("#to", 0.1)
        await b.ev("document.getElementById('to').value=%s" % json.dumps(n))
        await b.send("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        await b.send("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    check("Messages: two recipients", await b.ev("document.querySelectorAll('#to-chips li').length") == 2)
    await b.drop("#send-card", [f"{FIX}/beach.jpg"]); await b.until(READY + " === 1", 15)
    await b.type_text("two for one 67")
    await b.click("#send-btn", 2.0)
    js = await b.jobs(8)
    mine = [j for j in js if j.get("body") == "two for one 67"]
    check("Messages: multi-recipient MMS is two jobs, one per recipient", len(mine) == 2 and all(j.get("kind") == "mms" for j in mine), [j.get("to") for j in mine])
    check("Messages: composer cleared after the send", await b.ev(CHIPS) == 0 and await b.ev(TEXT) == "")


async def main():
    tag, w, h, scheme, mobile, fine = ("wide-light", 1280, 860, "light", False, True) if MODE == "wide" else ("narrow-dark", 375, 760, "dark", True, False)
    b = B(port=19633 if fine else 19634, fine_pointer=fine)
    await b.open()
    await b.send("Log.enable")
    await b.goto(BASE + "/login", 0.8)
    check(f"{tag}: login", await b.ev(LOGIN) == 200)
    await b.viewport(w, h, scheme, mobile=mobile)
    try:
        await h1_short(b, tag)
        await run_expiry(b, tag)
        await contacts(b, tag)
        await messages(b, tag)
        errs = [e for e in b.errors() if not (e.startswith("Failed to load resource") and ("422" in e or "404" in e))]   # the expiry scenario's own refused send / probe
        check(f"{tag}: no console errors", not errs, errs[:5])
    finally:
        b.close()
    print("FAILED: %d %s" % (len(FAILS), FAILS) if FAILS else "ALL OK")
    sys.exit(1 if FAILS else 0)

asyncio.run(main())
