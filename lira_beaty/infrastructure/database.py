"""Асинхронный слой PostgreSQL: SQLAlchemy 2.0 + asyncpg, миграции Alembic и сиды."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from .config import DATABASE_URL as CONFIG_DATABASE_URL
from .models import Base, Product, ProductCategory, Service

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI = ROOT_DIR / "alembic.ini"


def normalize_database_url(url: str) -> str:
    """Приводит postgres:// и postgresql:// к драйверу asyncpg."""
    value = (url or "").strip()
    for prefix in ("postgres://", "postgresql://"):
        if value.startswith(prefix):
            return "postgresql+asyncpg://" + value[len(prefix):]
    return value


DATABASE_URL = normalize_database_url(CONFIG_DATABASE_URL)
DATABASE_LABEL = make_url(DATABASE_URL).render_as_string(hide_password=True)


def make_engine(url: str | None = None, **kwargs) -> AsyncEngine:
    return create_async_engine(
        normalize_database_url(url or DATABASE_URL),
        pool_pre_ping=True,
        **kwargs,
    )


# Движок создаётся лениво: подключение к PostgreSQL происходит при первом запросе.
engine: AsyncEngine = make_engine()
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

SEED_SERVICES = [
    ("Женская стрижка", 60, 2500, "волосы"),
    ("Окрашивание", 150, 6500, "волосы"),
    ("Маникюр + покрытие", 90, 2800, "ногти"),
    ("Педикюр", 90, 3200, "ногти"),
    ("Уход за лицом", 60, 3500, "лицо"),
    ("Укладка", 45, 1800, "волосы"),
]

SEED_PRODUCTS = [
    (1, "Крем для рук «Шёлк»", "Уход", 890, 1090, "🧴", "Питание и мягкость на каждый день", "Хит"),
    (2, "Шампунь Balance", "Волосы", 1290, None, "🫧", "Деликатное очищение и блеск", None),
    (3, "Маска для волос Repair", "Волосы", 1590, None, "🧖", "Восстановление длины и кончиков", None),
    (4, "Масло для тела", "Тело", 1150, None, "🌼", "Шёлковая текстура с ароматом цветов", None),
    (5, "Сыворотка Glow", "Уход", 1890, 2190, "✨", "Увлажнение и сияющий тон", "−14%"),
    (6, "Массажная щётка", "Аксессуары", 690, None, "🪮", "Нежный массаж кожи головы", None),
]

SERVICE_CATEGORIES = {
    name: category for name, _, _, category in SEED_SERVICES
}


@asynccontextmanager
async def session_scope(session_factory: async_sessionmaker | None = None):
    """Транзакционная сессия: commit при успехе, rollback при исключении."""
    factory = session_factory or SessionLocal
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


def async_session(session_factory: async_sessionmaker | None = None):
    """Возвращает асинхронную сессию для ``async with async_session() as session``.

    Внутри используется ``async_sessionmaker`` (SessionLocal): при успешном
    выходе из блока транзакция фиксируется, при исключении — откатывается.
    """
    return session_scope(session_factory)


async def lock_key(session: AsyncSession, key: str) -> None:
    """Транзакционная advisory-блокировка PostgreSQL до конца транзакции."""
    await session.execute(
        text("select pg_advisory_xact_lock(hashtext(:key))"), {"key": key}
    )


async def lock_day(session: AsyncSession, *days: str | None) -> None:
    """Сериализует изменения записей на одну или несколько дат без гонок."""
    for day in sorted({str(day) for day in days if day}):
        await lock_key(session, f"booking-day:{day}")


async def seed_defaults(conn: AsyncConnection) -> None:
    """Заполняет каталоги значениями по умолчанию, только если таблицы пусты."""
    services = await conn.scalar(select(func.count()).select_from(Service))
    if not services:
        await conn.execute(
            insert(Service),
            [
                {
                    "name": name,
                    "duration": duration,
                    "price": price,
                    "category": category,
                    "active": 1,
                }
                for name, duration, price, category in SEED_SERVICES
            ],
        )
    products = await conn.scalar(select(func.count()).select_from(Product))
    if not products:
        await conn.execute(
            insert(Product),
            [
                {
                    "name": name,
                    "category": category,
                    "price": price,
                    "old_price": old_price,
                    "emoji": emoji,
                    "description": description,
                    "sale": sale,
                    "active": 1,
                }
                for _, name, category, price, old_price, emoji, description, sale in SEED_PRODUCTS
            ],
        )
    # Категории товаров хранятся отдельно: так на вкладке «Товары» можно
    # создать пустую категорию и наполнять её товарами.
    existing_categories = {
        str(name).casefold()
        for name in (await conn.execute(select(ProductCategory.name))).scalars()
    }
    product_categories = (
        await conn.execute(select(Product.category).distinct())
    ).scalars()
    missing = []
    for raw in product_categories:
        name = (raw or "").strip()
        if name and name.casefold() not in existing_categories:
            existing_categories.add(name.casefold())
            missing.append({"name": name})
    if missing:
        await conn.execute(insert(ProductCategory), missing)


def run_migrations(database_url: str | None = None) -> None:
    """Синхронная обёртка для Alembic (запускается в отдельном потоке)."""
    url = normalize_database_url(database_url or DATABASE_URL)
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ROOT_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")


async def init_db(database_url: str | None = None) -> None:
    """Применяет миграции Alembic и создаёт стартовые каталоги.

    Advisory-блокировка не даёт параллельным запускам (api_server, bot_only)
    одновременно мигрировать базу и дублировать стартовые позиции.
    """
    url = normalize_database_url(database_url or DATABASE_URL)
    # Для явного URL (тесты, CLI) используем отдельный NullPool-движок,
    # чтобы не смешивать его соединения с пулом основного приложения.
    own_engine = (
        make_engine(url, poolclass=NullPool) if database_url is not None else None
    )
    db_engine = own_engine if own_engine is not None else engine
    try:
        async with db_engine.begin() as conn:
            await conn.execute(
                text("select pg_advisory_xact_lock(hashtext(:key))"),
                {"key": "lira_beauty:init_db"},
            )
            await asyncio.to_thread(run_migrations, url)
            await seed_defaults(conn)
    finally:
        if own_engine is not None:
            await own_engine.dispose()


async def close_db() -> None:
    """Закрывает пул соединений при остановке процесса."""
    await engine.dispose()


__all__ = [
    "Base",
    "DATABASE_URL",
    "DATABASE_LABEL",
    "SERVICE_CATEGORIES",
    "SEED_PRODUCTS",
    "SEED_SERVICES",
    "SessionLocal",
    "async_session",
    "close_db",
    "engine",
    "init_db",
    "lock_day",
    "lock_key",
    "make_engine",
    "normalize_database_url",
    "run_migrations",
    "seed_defaults",
    "session_scope",
]
