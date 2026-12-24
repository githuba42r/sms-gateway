"""``python -m smsgw``: serve with waitress, scheduler enabled. ``python -m smsgw admin ...``: operator CLI."""
from __future__ import annotations

import logging
import os
import signal
import sys

from .app import create_app
from .config import load_settings


def make_server(app, settings, *, host=None, port=None):
    """The waitress server ``python -m smsgw`` runs. ``threads``: every open live-update stream (GET /api/v1/events)
    holds one worker thread, so WAITRESS_THREADS (default 32) stays above SSE_MAX_STREAMS (default 16; config.py
    enforces a margin). ``channel_request_lookahead`` lets waitress notice a client that went away while a stream is
    idle (environ ``waitress.client_disconnected``), so its thread is freed within about a second."""
    from waitress.server import create_server

    return create_server(app, host=settings.host if host is None else host,
                         port=settings.port if port is None else port,
                         threads=settings.waitress_threads, channel_request_lookahead=4)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        from .cli import run          # `admin ...`; anything else is a usage error (exit 2)
        return run(argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings(os.environ)
    app = create_app(settings, start_scheduler=True)
    server = make_server(app, settings)

    def _term(signum, _frame):
        logging.getLogger("smsgw").info("signal %s: shutting down", signum)
        app.extensions["scheduler"].stop()
        app.extensions["smsgw"].live.close_all()   # open event streams end; browsers reconnect to the next process
        raise SystemExit(0)   # unwinds server.run(); the finally block below closes it

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    logging.getLogger("smsgw").info("listening on %s:%s (%d threads, up to %d live-update streams)", settings.host,
                                    settings.port, settings.waitress_threads, settings.sse_max_streams)
    try:
        server.run()
    finally:
        app.extensions["scheduler"].stop()
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
