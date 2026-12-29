from pathlib import Path

from sqlalchemy import URL, create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..models import Base, Category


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
                cursor.execute("PRAGMA journal_mode = WAL")
            finally:
                cursor.close()

        @event.listens_for(self.engine, "begin")
        def _begin_immediate(connection):
            # Transaction-mode start so concurrent order writers serialize instead of upgrade-deadlocking.
            connection.exec_driver_sql("BEGIN IMMEDIATE")

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.session_factory() as session, session.begin():
            if session.scalars(select(Category.id)).first() is None:
                session.add_all([
                    Category(name="Main Dish", sort_order=0, is_active=True),
                    Category(name="Side", sort_order=1, is_active=True),
                    Category(name="Beverage", sort_order=2, is_active=True),
                ])

    def new_session(self) -> Session:
        return self.session_factory()

    def dispose(self) -> None:
        self.engine.dispose()
