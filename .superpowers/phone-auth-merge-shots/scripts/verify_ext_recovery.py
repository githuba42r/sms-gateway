"""Extension TOTP step "Lost your authenticator?" against the REAL server started with `servepa.py PORT on mail` (FakeMailer):
the challenge from the totp_required answer goes to /api/v1/auth/login/totp/email-recovery and a recovery mail is sent.
Usage: verify_ext_recovery.py PORT SPORT"""
import asyncio, sys, threading
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import verify_ext_real as V


async def main():
    srv = ThreadingHTTPServer(("127.0.0.1", V.SPORT), partial(SimpleHTTPRequestHandler, directory=V.EXT))
    srv.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    b = V.B(port=19900 + V.PORT % 90, extra_args=["--disable-web-security"])
    try:
        await b.open()
        await b.send("Page.addScriptToEvaluateOnNewDocument", source=V.STUB)
        V.phone("approve", False)
        await V.fresh(b)
        await V.start(b, "tina@example.com")
        V.check("code step shown", await b.wait("!document.getElementById('view-code').hidden", 20))
        V.check("lost-authenticator offer shown (server can send email)", await b.vis("#lost"))
        await b.shot(f"{V.OUT}/ext-real-6-lost.png", full=False)
        await b.click("#lost-send")
        V.check("sent notice shown", await b.wait("!document.getElementById('lost-sent').hidden", 6))
        sent = []
        for _ in range(40):                       # the mail service sends from its queue in the background
            sent = V.http("GET", "/__mail")[1]["sent"]
            if sent:
                break
            await asyncio.sleep(0.25)
        V.check("a recovery mail went to tina", any(m["to"] == "tina@example.com" for m in sent), sent)
        V.check("still on the code step", await b.vis("#view-code"))
        await b.shot(f"{V.OUT}/ext-real-7-lost-sent.png", full=False)
        errs = [e for e in b.events if e.get("method") == "Runtime.exceptionThrown"
                or (e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] == "error")]
        V.check("no console errors", not errs, errs[:2])
    finally:
        b.close(); srv.shutdown()
    print("FAILS:", V.FAILS); sys.exit(1 if V.FAILS else 0)


asyncio.run(main())
