"""``python -m smsgw``: serve with waitress, scheduler enabled. ``python -m smsgw admin ...``: operator CLI."""
from __future__ import annotations

import logging
import os
import signal
import sys

from .app import create_app
from .config import load_settings


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        from .cli import run          # `admin ...`; anything else is a usage error (exit 2)
        return run(argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings(os.environ)
    app = create_app(settings, start_scheduler=True)
    from waitress.server import create_server

    server = create_server(app, host=settings.host, port=settings.port)

    def _term(signum, _frame):
        logging.getLogger("smsgw").info("signal %s: shutting down", signum)
        app.extensions["scheduler"].stop()
        raise SystemExit(0)   # unwinds server.run(); the finally block below closes it

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    logging.getLogger("smsgw").info("listening on %s:%s", settings.host, settings.port)
    try:
        server.run()
    finally:
        app.extensions["scheduler"].stop()
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
