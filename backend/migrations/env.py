from alembic import context
from sqlalchemy.engine import Connection

from app.config import Settings
from app.db import create_database_engine, database_url
from app.models import Base


def include_name(name, type_, parent_names):
    return type_ != "table" or not name.startswith(("document_fts", "page_fts", "invoice_fts"))


def run_with_connection(connection: Connection) -> None:
    sqlite = connection.dialect.name == "sqlite"
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_name=include_name,
        render_as_batch=sqlite,
        transactional_ddl=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations() -> None:
    if context.is_offline_mode():
        url = database_url(Settings())
        context.configure(
            url=url,
            target_metadata=Base.metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    if (connection := context.config.attributes.get("connection")) is not None:
        run_with_connection(connection)
        return

    engine = create_database_engine(Settings())
    try:
        with engine.connect() as connection:
            run_with_connection(connection)
    finally:
        engine.dispose()


run_migrations()
