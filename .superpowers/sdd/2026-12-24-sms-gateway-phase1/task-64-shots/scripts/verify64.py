"""Task 64 headless Chromium checks against serve64.py: MMS on the Messages page, the Contacts page (drop on a row -> composer) and
conversation rows. 1280 light (fine pointer) and 375 dark. Usage: verify64.py PORT. Screenshots go to the parent folder; exit 1 on failure."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from cdp import Browser

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18764
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(SHOTS, "fixtures")
LOGIN = "(async()=>{const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'alice',password:'correct horse battery'})});return r.status})()"
FAILS = []
HSCROLL = "document.documentElement.scrollWidth > document.documentElement.clientWidth"
ANN, ANN2, BOB, CAT = "+61412345678", "+61455555555", "+61433333333", "+61444444444"
CHIPS = "document.querySelectorAll('#mms-chips .chip').length"
READY_ALL = "(()=>{const c=[...document.querySelectorAll('#mms-chips .chip')];return c.length>0&&c.every(x=>x.classList.contains('ready'))})()"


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
        x, y = await self.pos(sel)
        await self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        for t in ("mousePressed", "mouseReleased"):
            await self.send("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(wait)

    async def key(self, k, code=None, vk=0, wait=0.3, mod=0):
        for t in ("keyDown", "keyUp"):
            await self.send("Input.dispatchKeyEvent", type=t, key=k, code=code or k, windowsVirtualKeyCode=vk, modifiers=mod)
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

    async def drop(self, sel, paths, wait=0.3, probe=None):
        """A real (trusted) file drop; probe: JS evaluated while dragging over the element (returns its value)."""
        x, y = await self.pos(sel)
        data = {"items": [], "files": paths, "dragOperationsMask": 1}
        for t in ("dragEnter", "dragOver"):
            await self.send("Input.dispatchDragEvent", type=t, x=x, y=y, data=data)
            await asyncio.sleep(0.2)
        seen = await self.ev(probe) if probe else None
        await self.send("Input.dispatchDragEvent", type="drop", x=x, y=y, data=data)
        await asyncio.sleep(wait)
        return seen

    async def set_files(self, sel, paths):
        doc = await self.send("DOM.getDocument", depth=-1)
        node = await self.send("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=sel)
        await self.send("DOM.setFileInputFiles", files=paths, nodeId=node["nodeId"])

    def errors(self):
        out = []
        for e in self.events:
            if e.get("method") == "Runtime.exceptionThrown":
                out.append(str(e["params"]["exceptionDetails"].get("exception", {}).get("description", ""))[:200])
            if e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] in ("error", "warning"):
                out.append(str(e["params"]["args"])[:200])
            if e.get("method") == "Log.entryAdded" and e["params"]["entry"]["level"] == "error" \
                    and not e["params"]["entry"].get("url", "").endswith("/favicon.ico"):
                out.append(e["params"]["entry"]["text"] + " " + e["params"]["entry"].get("url", ""))
        return out


async def last_jobs(b, n=5):
    return await b.ev("(async()=>{const r=await (await fetch('/api/v1/messages?order=desc&limit=%d')).json();return r.messages})()" % n)


async def pick_device(b, name):
    await b.ev("(()=>{const s=document.getElementById('device');const o=[...s.options].find(x=>x.textContent.startsWith(%s));s.value=o.value;s.dispatchEvent(new Event('change',{bubbles:true}));return 1})()" % json.dumps(name))
    await asyncio.sleep(0.4)


async def messages_page(b, tag, mobile):
    print(f"-- {tag}: Messages page")
    await b.goto(BASE + "/", 1.5)
    check(f"{tag}: Attach button present, icon-only with a name", await b.ev("(()=>{const a=document.getElementById('mms-attach');return !!a&&a.getAttribute('aria-label').startsWith('Attach files')&&!a.textContent.trim()})()"))
    check(f"{tag}: chips box hidden until a file is attached", await b.ev("document.getElementById('mms-box').hidden"))
    check(f"{tag}: textarea still required (SMS unchanged)", await b.ev("document.getElementById('text').hasAttribute('required')"))
    await pick_device(b, "Pixel 8")
    # recipient + drop
    await b.click("#to"); await b.ev("document.getElementById('to').value=%s" % json.dumps(ANN))
    await b.key("Enter", "Enter", 13)
    check(f"{tag}: recipient chip added", await b.ev("document.querySelectorAll('#to-chips li').length===1"))
    if mobile:
        await b.set_files("#mms-file", [f"{FIX}/beach.jpg"])
        overlay = None
    else:
        overlay = await b.drop("#send-card", [f"{FIX}/beach.jpg"], wait=0.4, probe="(()=>{const o=document.getElementById('drop-overlay');return o&&!o.hidden?o.textContent:''})()")
        check(f"{tag}: drop overlay on the send card names recipient and SIM", "Drop to attach" in overlay and ANN in overlay and "SIM 1" in overlay, overlay)
        check(f"{tag}: overlay hidden after drop", await b.ev("document.getElementById('drop-overlay').hidden"))
    check(f"{tag}: dropped file becomes a chip", await b.until(CHIPS + " === 1"))
    check(f"{tag}: chip ready", await b.until(READY_ALL, 15))
    check(f"{tag}: chip has thumbnail", await b.ev("document.querySelectorAll('#mms-chips img.chip-thumb').length===1"))
    meter = await b.ev("document.getElementById('mms-meter-text').textContent")
    check(f"{tag}: meter against the SIM limit", "600 KB (SIM 1 carrier limit)" in meter, meter)
    check(f"{tag}: Beta badge shown (phone has MMS send)", await b.ev("!document.getElementById('mms-beta').hidden"))
    check(f"{tag}: subject button visible, send label MMS", await b.ev("!document.getElementById('mms-subject-btn').hidden && document.getElementById('send-btn').getAttribute('aria-label')==='Send MMS'"))
    check(f"{tag}: textarea no longer required with a file", await b.ev("!document.getElementById('text').hasAttribute('required')"))
    await b.shot(f"{SHOTS}/{tag}-messages-chip.png", full=False)
    # paste a second one
    await b.ev("""(async()=>{const c=document.createElement('canvas');c.width=300;c.height=200;const g=c.getContext('2d');g.fillStyle='#c33';g.fillRect(0,0,300,200);
      const blob=await new Promise(r=>c.toBlob(r,'image/png'));const dt=new DataTransfer();dt.items.add(new File([blob],'pasted.png',{type:'image/png'}));
      document.getElementById('text').dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));return 1})()""")
    check(f"{tag}: paste adds a chip", await b.until(CHIPS + " === 2"))
    check(f"{tag}: both ready", await b.until(READY_ALL, 15))
    # multi-recipient: second recipient, one request, both jobs
    await b.click("#to"); await b.ev("document.getElementById('to').value=%s" % json.dumps(BOB))
    await b.key("Enter", "Enter", 13)
    check(f"{tag}: two recipients", await b.ev("document.querySelectorAll('#to-chips li').length===2"))
    await b.click("#text"); await b.ev("(()=>{const t=document.getElementById('text');t.value=%s;t.dispatchEvent(new Event('input',{bubbles:true}));return 1})()" % json.dumps("two for one " + tag))
    await b.shot(f"{SHOTS}/{tag}-messages-multi.png", full=False)
    await b.key("Enter", "Enter", 13, mod=2)           # Ctrl+Enter
    check(f"{tag}: Ctrl+Enter sends; chips cleared", await b.until(CHIPS + " === 0", 10))
    check(f"{tag}: two jobs listed on the page", await b.until("document.querySelectorAll('#sent li').length===2"))
    jobs = await last_jobs(b, 6)
    mine = [j for j in jobs if j.get("kind") == "mms" and j.get("body") == "two for one " + tag] if jobs else []
    check(f"{tag}: both recipients got an MMS job with 2 attachments each", len(mine) == 2 and all(len(j["attachments"]) == 2 for j in mine),
          json.dumps([(j.get("address"), len(j.get("attachments", []))) for j in mine]))
    # plain SMS still works
    await b.ev("document.getElementById('text').value='plain sms'")
    await b.click("#send-btn", 1.0)
    check(f"{tag}: plain SMS still sends", await b.until("document.querySelectorAll('#sent li').length===4"))
    # MMS off: gating
    await pick_device(b, "Old Phone")
    if mobile:
        await b.set_files("#mms-file", [f"{FIX}/tall.jpg"])
    else:
        await b.drop("#send-card", [f"{FIX}/tall.jpg"], wait=0.4)
    check(f"{tag}: chip for the MMS-off phone", await b.until(CHIPS + " === 1"))
    await b.until(READY_ALL, 15)
    reason = await b.ev("document.getElementById('mms-reason').textContent")
    check(f"{tag}: refusal text when MMS send is off", "cannot send MMS yet" in reason and "MMS sending (Beta)" in reason, reason)
    check(f"{tag}: no Beta badge when the phone has MMS send off", await b.ev("document.getElementById('mms-beta').hidden"))
    await b.ev("document.getElementById('text').value='x'")
    await b.click("#send-btn", 0.8)
    fl = await b.ev("document.getElementById('flash').textContent")
    check(f"{tag}: send refused in the page", "Not sent" in fl, fl)
    await b.shot(f"{SHOTS}/{tag}-messages-off.png", full=False)
    # switching back re-evaluates the meter / gating
    await pick_device(b, "Pixel 8")
    check(f"{tag}: switching to the MMS phone clears the refusal", await b.ev("document.getElementById('mms-reason').hidden"))
    await b.click("#mms-chips .chip-remove", 0.4)
    check(f"{tag}: no h-scroll", not await b.ev(HSCROLL))


async def contacts_page(b, tag, mobile):
    print(f"-- {tag}: Contacts page")
    await b.goto(BASE + "/contacts", 1.8)
    check(f"{tag}: rows loaded", await b.until("document.querySelectorAll('#cb-list .cb-row').length===2"))
    check(f"{tag}: attach button on each row, named", await b.ev("[...document.querySelectorAll('#cb-list .cb-attach')].every(b=>/^Message .* with attached files$/.test(b.getAttribute('aria-label')))"))
    ann = "#cb-list li.cb-row:nth-child(1)"
    name = await b.ev("document.querySelector('#cb-list li.cb-row .cb-name').textContent")
    # non-file drag ignored
    await b.ev("""(()=>{const li=document.querySelector('#cb-list li.cb-row');const dt=new DataTransfer();dt.setData('text/plain','hello');
      li.dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:dt}));return 1})()""")
    check(f"{tag}: non-file drag does not highlight", await b.ev("!document.querySelector('#cb-list .drop-target')"))
    if mobile:                                         # touch: the row's Attach button is the alternative
        await b.click(ann + " .cb-attach", 0.6)
        check(f"{tag}: attach button opens the composer", await b.ev("!document.getElementById('cp-panel').hidden"))
        await b.set_files("#mms-file", [f"{FIX}/beach.jpg"])
    else:
        probe = "[document.querySelectorAll('#cb-list .drop-target').length, document.getElementById('sg-live').textContent]"
        seen = await b.drop(ann, [f"{FIX}/beach.jpg"], wait=0.8, probe=probe)
        check(f"{tag}: row highlighted and announced while a file is dragged over", seen[0] == 1 and "Drop files to message" in seen[1], seen)
        check(f"{tag}: highlight gone after drop", await b.ev("document.querySelectorAll('#cb-list .drop-target').length===0"))
    check(f"{tag}: composer open beside the row", await b.ev("!document.getElementById('cp-panel').hidden"))
    check(f"{tag}: recipient pre-filled with the contact", await b.ev("document.getElementById('cp-name').textContent")== name)
    check(f"{tag}: number choice offered (2 numbers)", await b.ev("(()=>{const s=document.getElementById('cp-number');return !document.getElementById('cp-num-field').hidden&&s.options.length===2&&s.value===%s})()" % json.dumps(ANN)))
    check(f"{tag}: open-conversation link", await b.ev("document.getElementById('cp-open').getAttribute('href')") == "/conversation/%2B61412345678")
    check(f"{tag}: chip appears and uploads", await b.until(CHIPS + " === 1") and await b.until(READY_ALL, 15))
    await pick_device(b, "Pixel 8")
    meter = await b.ev("document.getElementById('mms-meter-text').textContent")
    check(f"{tag}: meter against the SIM limit", "600 KB" in meter, meter)
    # choose the second number
    await b.ev("(()=>{const s=document.getElementById('cp-number');s.value=%s;s.dispatchEvent(new Event('change',{bubbles:true}));return 1})()" % json.dumps(ANN2))
    check(f"{tag}: link follows the number choice", await b.ev("document.getElementById('cp-open').getAttribute('href')") == "/conversation/%2B61455555555")
    await b.ev("(()=>{const t=document.getElementById('text');t.value=%s;t.dispatchEvent(new Event('input',{bubbles:true}));return 1})()" % json.dumps("from contacts " + tag))
    await b.shot(f"{SHOTS}/{tag}-contacts-composer.png", full=False)
    check(f"{tag}: no h-scroll with composer", not await b.ev(HSCROLL))
    r = await b.ev("(()=>{const r=document.getElementById('cp-panel').getBoundingClientRect();return [r.left,r.top,r.right,r.bottom,innerWidth,innerHeight]})()")
    check(f"{tag}: composer inside the viewport", r[0] >= 0 and r[2] <= r[4] + 1 and r[1] >= 0 and r[3] <= r[5] + 1, r)
    await b.click("#text", 0.2)
    await b.key("Enter", "Enter", 13, mod=2)
    check(f"{tag}: Ctrl+Enter sends, composer closes", await b.until("document.getElementById('cp-panel').hidden", 10))
    fl = await b.until("document.getElementById('flash').textContent.includes('queued')", 5)
    check(f"{tag}: result flash", fl)
    jobs = await last_jobs(b, 4)
    j = [x for x in (jobs or []) if x.get("body") == "from contacts " + tag]
    check(f"{tag}: MMS job to the chosen number with the attachment", len(j) == 1 and j[0].get("kind") == "mms" and len(j[0]["attachments"]) == 1, json.dumps(j)[:200])
    # Escape discards
    await b.click(ann + " .cb-attach", 0.5)
    check(f"{tag}: attach button opens the composer (no files)", await b.ev("!document.getElementById('cp-panel').hidden"))
    await b.key("Escape", "Escape", 27)
    check(f"{tag}: Escape closes it", await b.ev("document.getElementById('cp-panel').hidden"))
    # MMS-off phone gating in the popover
    await b.click(ann + " .cb-attach", 0.5)
    await pick_device(b, "Old Phone")
    await b.set_files("#mms-file", [f"{FIX}/tall.jpg"])
    await b.until(CHIPS + " === 1")
    await b.until(READY_ALL, 15)
    reason = await b.ev("document.getElementById('mms-reason').textContent")
    check(f"{tag}: refusal text in the popover when MMS is off", "cannot send MMS yet" in reason, reason)
    await b.shot(f"{SHOTS}/{tag}-contacts-off.png", full=False)
    await b.click("#cp-close", 0.5)
    check(f"{tag}: close discards the files", await b.ev("document.getElementById('cp-panel').hidden") and await b.ev(CHIPS) == 0)
    check(f"{tag}: no h-scroll at the end", not await b.ev(HSCROLL))


async def conv_row_drop(b, tag):
    print(f"-- {tag}: conversation rows")
    await b.goto(BASE + "/conversations", 1.8)
    await b.until("document.querySelectorAll('#conversations li').length>=3")
    await b.drop("#conversations a[data-number='+61433333333']", [f"{FIX}/beach.jpg"], wait=1.0)
    pv = await b.ev("location.pathname")
    check(f"{tag}: drop on a conversation row opens it", pv == "/conversation/%2B61433333333", pv)
    check(f"{tag}: ...with the file attached, not sent", await b.until(CHIPS + " === 1"))
    check(f"{tag}: ...and it uploads", await b.until(READY_ALL, 15))
    await b.shot(f"{SHOTS}/{tag}-conv-row-drop.png", full=False)
    # a row drag to the trash still works afterwards
    await b.click("#mms-chips .chip-remove", 0.5)
    ev = await b.ev("""(()=>{const li=document.querySelector("#conversations li[data-number='+61444444444']");const a=li.querySelector('a');window.__dt=new DataTransfer();
      a.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,pointerType:'mouse'}));
      return a.dispatchEvent(new DragEvent('dragstart',{bubbles:true,cancelable:true,dataTransfer:window.__dt}))})()""")
    await asyncio.sleep(0.4)
    check(f"{tag}: drag of a row to the trash still starts (logic coexists)", await b.until("document.getElementById('convs').classList.contains('is-dragging')", 2) and ev is True)
    await b.ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")


async def run(b, tag, w, h, scheme, mobile):
    print(f"== {tag}")
    await b.viewport(w, h, scheme, mobile=mobile)
    await messages_page(b, tag, mobile)
    await contacts_page(b, tag, mobile)
    if not mobile:
        await conv_row_drop(b, tag)


async def main():
    for tag, w, h, scheme, mobile, fine in (("wide-light", 1280, 860, "light", False, True), ("narrow-dark", 375, 760, "dark", True, False)):
        b = B(port=19433 if fine else 19434, fine_pointer=fine)
        await b.open()
        await b.send("Log.enable")
        await b.goto(BASE + "/login", 0.8)
        check(f"{tag}: login", await b.ev(LOGIN) == 200)
        try:
            await run(b, tag, w, h, scheme, mobile)
            errs = b.errors()
            check(f"{tag}: no console errors", not errs, errs[:5])
        finally:
            b.close()
    print("FAILED: %d" % len(FAILS) if FAILS else "ALL OK")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
