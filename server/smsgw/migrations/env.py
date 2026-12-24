from alembic import context

from smsgw.db.engine import make_engine
from smsgw.db.schema import metadata

config = context.config


def run() -> None:
    engine = make_engine(config.attributes["url"])
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=metadata, compare_type=True,
                          render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
