"""Подключение к SQLite и инициализация схемы."""

import sqlite3

from .config import DB_PATH

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

SCHEMA = """
create table if not exists services(
    id integer primary key,
    name text not null,
    duration int not null default 60,
    price int not null default 0,
    category text not null default 'другое',
    active int not null default 1
);
create table if not exists users(
    id integer primary key,
    first_name text not null default '',
    last_name text not null default '',
    username text not null default '',
    photo_url text not null default '',
    created real not null,
    updated real not null
);
create table if not exists promos(code text primary key, kind text, value int, max_uses int default 0,
                                  used int default 0, expires text, active int default 1);
create table if not exists bookings(id integer primary key autoincrement, user_id int, user_name text,
    service_id int, day text, time text, price int, promo text, status text, created real, charge_id text);
create table if not exists products(
    id integer primary key, name text not null, category text not null, price int not null,
    old_price int, emoji text not null, description text not null, sale text,
    active int not null default 1
);
create table if not exists product_orders(
    id integer primary key autoincrement, user_id int not null,
    status text not null, total int not null, created real not null
);
create table if not exists product_order_items(
    id integer primary key autoincrement, order_id int not null, product_id int not null,
    name text not null, price int not null, quantity int not null
);
create index if not exists product_orders_user_created
    on product_orders(user_id, created desc);
create index if not exists product_order_items_order
    on product_order_items(order_id);
"""

# Индексы по категориям: ускоряют выдачу каталога и группировку.
INDEXES = """
create index if not exists idx_products_category on products(category);
create index if not exists idx_products_active_category on products(active, category);
create index if not exists idx_services_category on services(category);
create index if not exists idx_services_active_category on services(active, category);
"""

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


def _columns(table: str) -> set[str]:
    return {row["name"] for row in db.execute(f"pragma table_info({table})")}


def _migrate_services() -> None:
    """Добавляет категории и активность в старые базы без этих колонок."""
    columns = _columns("services")
    added_category = "category" not in columns
    if added_category:
        db.execute(
            "alter table services add column category text not null default 'другое'"
        )
    if "active" not in columns:
        db.execute(
            "alter table services add column active int not null default 1"
        )
    if added_category:
        # Заполняем категории только при первом добавлении колонки,
        # чтобы не перезаписывать выбор админа при каждом запуске.
        for name, category in SERVICE_CATEGORIES.items():
            db.execute(
                "update services set category=? where name=? and "
                "(category is null or category='' or category='другое')",
                (category, name),
            )
    db.commit()


def init_db() -> None:
    """Создаёт таблицы, индексы и заполняет каталоги при первом запуске."""
    db.executescript(SCHEMA)
    _migrate_services()
    db.executescript(INDEXES)
    if not db.execute("select 1 from services").fetchone():
        db.executemany(
            "insert into services(name,duration,price,category) values(?,?,?,?)",
            SEED_SERVICES,
        )
    if not db.execute("select 1 from products").fetchone():
        db.executemany(
            "insert into products(id,name,category,price,old_price,emoji,description,sale) "
            "values(?,?,?,?,?,?,?,?)",
            SEED_PRODUCTS,
        )
    db.commit()
