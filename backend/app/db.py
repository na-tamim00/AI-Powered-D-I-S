import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from .config import PROJECT_ROOT, Settings

DEFAULT_DATABASE = Path("data/document_intelligence.sqlite3")
BUSY_TIMEOUT_MS = 5_000


def database_url(settings: Settings) -> URL:
    if settings.database_url is None:
        url = URL.create("sqlite+pysqlite", database=DEFAULT_DATABASE.as_posix())
    else:
        url = make_url(settings.database_url.get_secret_value())
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        if url.query.get("uri") == "true":
            raise ValueError("Use a SQLite filesystem path or :memory: for DATABASE_URL.")
        url = url.set(database=str((PROJECT_ROOT / url.database).resolve()))
    return url


def create_database_engine(settings: Settings) -> Engine:
    url = database_url(settings)
    if url.get_backend_name() != "sqlite":
        return create_engine(url, hide_parameters=True)

    if url.database not in (None, "", ":memory:"):
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url,
        connect_args={"autocommit": False},
        hide_parameters=True,
    )
    event.listen(engine, "connect", configure_sqlite)
    return engine


def configure_sqlite(connection: sqlite3.Connection, _: object) -> None:
    previous_autocommit = connection.autocommit
    connection.autocommit = True
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA journal_mode = WAL")
            mode = cursor.fetchone()[0]
            if mode not in ("wal", "memory"):
                raise RuntimeError("SQLite could not enable WAL mode.")
        finally:
            cursor.close()
    finally:
        connection.autocommit = previous_autocommit


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, autobegin=False)
