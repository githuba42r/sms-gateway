import asyncio, json, subprocess, tempfile, time, urllib.request, base64, os, shutil
import websockets

class Browser:
    def __init__(self, port=19222, fine_pointer=False, extra_args=()):
        self.port = port
        self.dir = tempfile.mkdtemp(prefix="cdp-")
        self.proc = subprocess.Popen(["/usr/bin/chromium", "--headless=new", "--no-sandbox", "--disable-gpu", f"--remote-debugging-port={port}",
                                      f"--user-data-dir={self.dir}", "--hide-scrollbars"] + list(extra_args)
                                     + (["--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4"] if fine_pointer else [])
                                     + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                self.ws_url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]; break
            except Exception:
                time.sleep(.2)
        self.id = 0

    async def open(self):
        self.ws = await websockets.connect(self.ws_url, max_size=None)
        self.events = []
        await self.send("Page.enable"); await self.send("Runtime.enable"); await self.send("Accessibility.enable")

    async def send(self, method, **params):
        self.id += 1; i = self.id
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == i:
                if "error" in m: raise RuntimeError(m["error"])
                return m["result"]
            self.events.append(m)

    async def goto(self, url, wait=0.8):
        await self.send("Page.navigate", url=url)
        await asyncio.sleep(wait)

    async def ev(self, expr):
        r = await self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r: raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")

    async def viewport(self, w, h, scheme=None, mobile=False):
        await self.send("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        feats = [{"name": "prefers-color-scheme", "value": scheme}] if scheme else []
        await self.send("Emulation.setEmulatedMedia", features=feats)

    async def shot(self, path, full=True):
        r = await self.send("Page.captureScreenshot", format="png", captureBeyondViewport=full)
        open(path, "wb").write(base64.b64decode(r["data"]))

    async def key(self, key, code=None, vk=None):
        for t in ("keyDown", "keyUp"):
            await self.send("Input.dispatchKeyEvent", type=t, key=key, code=code or key, windowsVirtualKeyCode=vk or 0)

    def close(self):
        self.proc.terminate()
        shutil.rmtree(self.dir, ignore_errors=True)

LOGIN = """(async()=>{const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'boss',password:'correct horse battery'})});return r.status})()"""
