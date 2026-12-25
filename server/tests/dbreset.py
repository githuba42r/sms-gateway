"""Drop every table: the database reset used by the conftest files (importable by name from any of them)."""
from sqlalchemy import text

from smsgw.db.schema import metadata


def _reset(engine):
    with engine.begin() as c:
        if engine.dialect.name == "mysql":
            c.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        metadata.drop_all(c)
        c.execute(text("DROP TABLE IF EXISTS alembic_version"))
        if engine.dialect.name == "mysql":
            c.execute(text("SET FOREIGN_KEY_CHECKS=1"))
