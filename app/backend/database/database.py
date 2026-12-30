import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import URL, create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..models import Base, Category
from .migrations import run_migrations

_immediate = ContextVar("sqlite_immediate", default=False)


@contextmanager
def immediate_begin(session):
    token = _immediate.set(True)
    try:
        with session.begin():
            yield
    finally:
        _immediate.reset(token)


class Database:
    """SQLAlchemy engine/session owner and schema initializer."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(Path(db_path).resolve())
        self.engine: Engine = create_engine(
            URL.create("sqlite", database=self.db_path),
            connect_args={"isolation_level": None, "timeout": 5.0, "check_same_thread": False},
        )
        self._register_events()
        self.session_factory: sessionmaker[Session] = sessionmaker(bind=self.engine, class_=Session)

    def _register_events(self) -> None:
        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute("PRAGMA busy_timeout = 5000")
                deadline = time.monotonic() + 5.0
                while True:
                    try:
                        cursor.execute("PRAGMA journal_mode = WAL")
                        break
                    except sqlite3.OperationalError as exc:
                        if ("locked" not in str(exc).lower() and "busy" not in str(exc).lower()) or \
                                time.monotonic() >= deadline:
                            raise
                        time.sleep(0.02)
            finally:
                cursor.close()

        @event.listens_for(self.engine, "begin")
        def _begin_transaction(connection):
            # Writes take the lock up front; reads stay deferred so they can run together.
            connection.exec_driver_sql("BEGIN IMMEDIATE" if _immediate.get() else "BEGIN")

    def init_schema(self) -> None:
        token = _immediate.set(True)
        try:
            with self.engine.begin() as conn:
                categories_existed = inspect(conn).has_table("categories")
                Base.metadata.create_all(bind=conn)
                run_migrations(conn)
                if not categories_existed:
                    conn.execute(Category.__table__.insert(), [
                        {"name": "Main Dish", "sort_order": 0, "is_active": True},
                        {"name": "Side", "sort_order": 1, "is_active": True},
                        {"name": "Beverage", "sort_order": 2, "is_active": True},
                    ])
        finally:
            _immediate.reset(token)

    def new_session(self) -> Session:
        return self.session_factory()

    def dispose(self) -> None:
        self.engine.dispose()
