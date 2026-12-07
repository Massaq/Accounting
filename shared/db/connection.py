from __future__ import annotations
import os
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Iterator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from shared.db.orm_models import Base, ExchangeRateORM


def normalize_database_url(raw_url: str) -> str:
    """Приводить URL підключення до формату SQLAlchemy 2.x (psycopg 3 або SQLite)."""
    if raw_url == ":memory:":
        return "sqlite:///:memory:"
    if raw_url.startswith("postgres://"):
        return "postgresql+psycopg://" + raw_url[len("postgres://"):]
    if raw_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw_url[len("postgresql://"):]
    if raw_url.startswith(("postgresql+psycopg://", "sqlite://")):
        return raw_url
    return f"sqlite:///{raw_url}"


class DatabaseManager:
    """Менеджер підключень SQLAlchemy 2.x (PostgreSQL 16 + psycopg 3 або SQLite) з ACID-транзакціями."""

    def __init__(self, dsn_or_path: Optional[str] = None) -> None:
        raw = dsn_or_path if dsn_or_path is not None else os.getenv("DATABASE_URL", "personal_accounting.db")
        self.url = normalize_database_url(raw)
        self.is_postgres = self.url.startswith("postgresql+psycopg://")

        if self.url == "sqlite:///:memory:":
            self.engine: Engine = create_engine(
                self.url,
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
                future=True,
            )
        elif self.url.startswith("sqlite:///"):
            self.engine = create_engine(
                self.url,
                connect_args={"check_same_thread": False},
                future=True,
            )
        else:
            self.engine = create_engine(
                self.url,
                pool_pre_ping=True,
                pool_size=5,
                max_overflow=10,
                future=True,
            )

        if not self.is_postgres:
            @event.listens_for(self.engine, "connect")
            def _configure_sqlite(dbapi_conn, _record):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
                dbapi_conn.create_function(
                    "LOWER", 1, lambda s: s.lower() if isinstance(s, str) else s
                )

        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    @property
    def backend_name(self) -> str:
        return "PostgreSQL 16 (SQLAlchemy 2.x + psycopg 3)" if self.is_postgres else f"SQLite (SQLAlchemy 2.x)"

    def init_schema(self) -> None:
        """Створює схему таблиць (для SQLite/тестів) та базові курси валют."""
        Base.metadata.create_all(self.engine)
        with self.session() as session:
            defaults = {
                "UAH": Decimal("1.0000"),
                "USD": Decimal("41.5000"),
                "EUR": Decimal("44.2000"),
            }
            for code, rate in defaults.items():
                if session.get(ExchangeRateORM, code) is None:
                    session.add(ExchangeRateORM(currency=code, rate_to_uah=rate, updated_at=datetime.now()))

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Атомарний транзакційний контекст SQLAlchemy Session (commit або rollback)."""
        sess: Session = self._session_factory()
        try:
            yield sess
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def close(self) -> None:
        self.engine.dispose()
