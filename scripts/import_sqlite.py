"""Перенос данных из старого SQLite (salon.db) в PostgreSQL.

Запуск:
    python scripts/import_sqlite.py
    python scripts/import_sqlite.py --sqlite salon.db --database-url postgresql+asyncpg://...
    python scripts/import_sqlite.py --replace   # очистить таблицы PostgreSQL перед переносом

Таблица должна быть пустой (иначе скрипт остановится и попросит --replace).
Повторный запуск с --replace безопасен: данные переносятся из SQLite заново.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import sys
from pathlib import Path

import asyncpg
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lira_beaty.infrastructure.database import normalize_database_url, run_migrations  # noqa: E402

TABLES: dict[str, tuple[tuple[str, ...], str]] = {
    "services": (
        ("id", "name", "duration", "price", "category", "active"),
        "id",
    ),
    "users": (
        (
            "id",
            "first_name",
            "last_name",
            "username",
            "photo_url",
            "created",
            "updated",
        ),
        "id",
    ),
    "promos": (
        ("code", "kind", "value", "max_uses", "used", "expires", "active"),
        "code",
    ),
    "bookings": (
        (
            "id",
            "user_id",
            "user_name",
            "service_id",
            "day",
            "time",
            "price",
            "promo",
            "status",
            "created",
            "charge_id",
        ),
        "id",
    ),
    "products": (
        (
            "id",
            "name",
            "category",
            "price",
            "old_price",
            "emoji",
            "description",
            "sale",
            "active",
        ),
        "id",
    ),
    "product_orders": (
        ("id", "user_id", "status", "total", "created"),
        "id",
    ),
    "product_order_items": (
        ("id", "order_id", "product_id", "name", "price", "quantity"),
        "id",
    ),
}


def _sqlite_rows(path: Path) -> dict[str, list[tuple]]:
    if not path.is_file():
        raise SystemExit(f"Файл SQLite не найден: {path}")
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        existing = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type = 'table'"
            )
        }
        data: dict[str, list[tuple]] = {}
        for table, (columns, _) in TABLES.items():
            if table not in existing:
                data[table] = []
                continue
            present = {
                row[1] for row in connection.execute(f'pragma table_info("{table}")')
            }
            selected = [column for column in columns if column in present]
            column_sql = ", ".join(f'"{column}"' for column in selected)
            rows = connection.execute(
                f'select {column_sql} from "{table}" order by rowid'
            ).fetchall()
            data[table] = [tuple(row[column] for column in columns) for row in rows]
        return data
    finally:
        connection.close()


async def _import(database_url: str, data: dict[str, list[tuple]], replace: bool) -> None:
    parsed = make_url(database_url)
    if parsed.drivername != "postgresql+asyncpg":
        raise SystemExit(
            "DATABASE_URL должен начинаться с postgresql+asyncpg:// "
            "(postgres:// и postgresql:// нормализуются автоматически)"
        )
    dsn = parsed.set(drivername="postgresql").render_as_string(hide_password=False)
    connection = await asyncpg.connect(dsn)
    try:
        counts = {
            table: await connection.fetchval(f'select count(*) from "{table}"')
            for table in TABLES
        }
        if any(counts.values()) and not replace:
            non_empty = ", ".join(
                f"{table}={count}" for table, count in counts.items() if count
            )
            raise SystemExit(
                "Таблицы PostgreSQL уже содержат данные "
                f"({non_empty}). Запустите с --replace, чтобы заменить их данными "
                "из SQLite."
            )
        async with connection.transaction():
            if replace:
                tables_sql = ", ".join(f'"{table}"' for table in TABLES)
                await connection.execute(
                    f"TRUNCATE TABLE {tables_sql} RESTART IDENTITY CASCADE"
                )
            for table, (columns, pk) in TABLES.items():
                rows = data[table]
                if not rows:
                    continue
                column_sql = ", ".join(f'"{column}"' for column in columns)
                placeholders = ", ".join(f"${index}" for index in range(1, len(columns) + 1))
                updates = ", ".join(
                    f'"{column}" = excluded."{column}"'
                    for column in columns
                    if column != pk
                )
                conflict = (
                    f' ON CONFLICT ("{pk}") DO UPDATE SET {updates}'
                    if updates
                    else f' ON CONFLICT ("{pk}") DO NOTHING'
                )
                await connection.executemany(
                    f'INSERT INTO "{table}" ({column_sql}) VALUES ({placeholders}){conflict}',
                    rows,
                )
            for table in TABLES:
                if table in ("promos", "users"):
                    continue
                await connection.execute(
                    f"select setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"coalesce((select max(id) from \"{table}\"), 1), "
                    f"exists(select 1 from \"{table}\"))"
                )
    finally:
        await connection.close()


def main(argv: list[str] | None = None) -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sqlite",
        default=os.getenv("DB_PATH", "salon.db"),
        help="путь к старому файлу SQLite (по умолчанию DB_PATH или salon.db)",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", ""),
        help="строка подключения PostgreSQL (по умолчанию DATABASE_URL из .env)",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="очистить таблицы PostgreSQL перед переносом",
    )
    args = parser.parse_args(argv)

    sqlite_path = Path(args.sqlite)
    if not sqlite_path.is_absolute():
        sqlite_path = ROOT / sqlite_path
    database_url = normalize_database_url(args.database_url)
    if not database_url.startswith("postgresql+asyncpg://"):
        raise SystemExit("Не задан DATABASE_URL (postgresql+asyncpg://...)")

    data = _sqlite_rows(sqlite_path)
    run_migrations(database_url)
    asyncio.run(_import(database_url, data, args.replace))
    for table, rows in data.items():
        print(f"{table}: {len(rows)}")


if __name__ == "__main__":
    main()
