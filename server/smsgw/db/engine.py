"""Engine construction and migrations (SQLite / PostgreSQL / MySQL)."""
from __future__ import annotations

from importlib import resources
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event

# Shipped as package data (smsgw/migrations) so wheels and the Docker image can migrate.
MIGRATIONS_DIR = Path(str(resources.files("smsgw") / "migrations"))


def normalize_url(url: str) -> str:
    """Map bare dialect URLs onto the drivers we ship."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url[len("mysql://"):]
    return url


def make_engine(url: str) -> Engine:
    url = normalize_url(url)
    kwargs: dict = {"future": True}
    if not url.startswith("sqlite"):
        kwargs["pool_pre_ping"] = True
    engine = create_engine(url, **kwargs)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    return engine


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["url"] = normalize_url(url)
    return cfg


def run_migrations(url: str, *, master_key: bytes | None = None, region: str | None = None) -> None:
    """Upgrade to head. ``master_key``/``region`` are only used by data migrations that need them (0016 indexes the SIM
    numbers); without them such a backfill is left to the application start."""
    cfg = alembic_config(url)
    if master_key is not None:
        cfg.attributes["master_key"] = master_key
        cfg.attributes["region"] = region
    command.upgrade(cfg, "head")
