"""Инфраструктура тестов на PostgreSQL.

Тесты работают с отдельной базой (TEST_DATABASE_URL или DATABASE_URL + суффикс
``_test``). Перед каждым тестом таблицы очищаются, а database.SessionLocal
подменяется на сессию тестовой базы. Движок использует NullPool, поэтому его
можно безопасно использовать из разных циклов asyncio (каждый asyncio.run).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from unittest.mock import patch

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

TABLES = (
    "product_order_items",
    "product_orders",
    "bookings",
    "promos",
    "products",
    "product_categories",
    "services",
    "users",
)
SERIAL_TABLES = (
    "services",
    "products",
    "product_categories",
    "bookings",
    "product_orders",
    "product_order_items",
)


def normalize_database_url(url: str) -> str:
    value = (url or "").strip()
    for prefix in ("postgres://", "postgresql://"):
        if value.startswith(prefix):
            return "postgresql+asyncpg://" + value[len(prefix):]
    return value


def test_database_url() -> str:
    explicit = os.getenv("TEST_DATABASE_URL", "").strip()
    if explicit:
        return normalize_database_url(explicit)
    raw = os.getenv("DATABASE_URL", "").strip()
    if not raw:
        raw = "postgresql+asyncpg://postgres:postgres@localhost:5432/lira_beauty"
    url = make_url(normalize_database_url(raw))
    name = url.database or "lira_beauty"
    if not name.endswith("_test"):
        name += "_test"
    return url.set(database=name).render_as_string(hide_password=False)


TEST_DATABASE_URL = test_database_url()

_schema_ready = False


def run(coro):
    """Выполняет корутину в отдельном цикле событий (стиль unittest)."""
    return asyncio.run(coro)


def ensure_schema() -> None:
    """Один раз применяет миграции Alembic к тестовой базе."""
    global _schema_ready
    if _schema_ready:
        return
    from lira_beaty.infrastructure import database

    database.run_migrations(TEST_DATABASE_URL)
    _schema_ready = True
    for name in ("alembic", "alembic.runtime.migration", "sqlalchemy.engine"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def _sync_sequences(conn) -> None:
    for table in SERIAL_TABLES:
        await conn.execute(
            text(
                f"select setval(pg_get_serial_sequence('{table}', 'id'), "
                f"coalesce((select max(id) from {table}), 1), "
                f"exists(select 1 from {table}))"
            )
        )


async def _fetch(url: str, sql: str, params=None, *, mode: str):
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            if mode == "scalar":
                return result.scalar() if result.returns_rows else None
            if not result.returns_rows:
                return None if mode == "one" else []
            if mode == "one":
                row = result.mappings().first()
                return dict(row) if row is not None else None
            return [dict(row) for row in result.mappings().all()]
    finally:
        await engine.dispose()


def fetch_all(sql: str, params=None, url: str = TEST_DATABASE_URL):
    return run(_fetch(url, sql, params, mode="all"))


def fetch_one(sql: str, params=None, url: str = TEST_DATABASE_URL):
    return run(_fetch(url, sql, params, mode="one"))


def fetch_scalar(sql: str, params=None, url: str = TEST_DATABASE_URL):
    return run(_fetch(url, sql, params, mode="scalar"))


def execute_sql(sql: str, params=None, url: str = TEST_DATABASE_URL):
    return run(_fetch(url, sql, params, mode="all"))


class TestDatabase:
    """Тестовая база: чистая схема и подмена database.SessionLocal."""

    def __init__(self):
        ensure_schema()
        from lira_beaty.infrastructure import database

        self.database = database
        self.engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False
        )
        self._patcher = patch.object(
            database, "SessionLocal", self.session_factory
        )

    def start(self):
        self._patcher.start()
        self.clear()
        return self

    def stop(self):
        try:
            self._patcher.stop()
        finally:
            run(self.engine.dispose())

    # ── подготовка данных ──

    async def _clear_async(self):
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE TABLE "
                    + ", ".join(TABLES)
                    + " RESTART IDENTITY CASCADE"
                )
            )

    def clear(self):
        run(self._clear_async())

    async def _seed_async(self, statements):
        async with self.engine.begin() as conn:
            for statement in statements:
                if isinstance(statement, tuple):
                    sql, params = statement
                else:
                    sql, params = statement, None
                await conn.execute(text(sql), params or {})
            await _sync_sequences(conn)

    def seed(self, *statements):
        """Выполняет INSERT/CREATE в одной транзакции и синхронизирует sequence.

        Элемент — SQL-строка либо пара (SQL, params).
        """
        run(self._seed_async(statements))

    # ── запросы для проверок ──

    def rows(self, sql: str, params=None):
        return fetch_all(sql, params)

    def one(self, sql: str, params=None):
        return fetch_one(sql, params)

    def scalar(self, sql: str, params=None):
        return fetch_scalar(sql, params)

    def execute(self, sql: str, params=None):
        return execute_sql(sql, params)
