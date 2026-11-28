"""Подключение к SQLite и инициализация схемы."""

import sqlite3

from config import DB_PATH

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

SCHEMA = """
create table if not exists services(id integer primary key, name text, duration int, price int);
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

SEED_SERVICES = [
    ("Женская стрижка", 60, 2500),
    ("Окрашивание", 150, 6500),
    ("Маникюр + покрытие", 90, 2800),
    ("Педикюр", 90, 3200),
    ("Уход за лицом", 60, 3500),
    ("Укладка", 45, 1800),
]

SEED_PRODUCTS = [
    (1, "Крем для рук «Шёлк»", "Уход", 890, 1090, "🧴", "Питание и мягкость на каждый день", "Хит"),
    (2, "Шампунь Balance", "Волосы", 1290, None, "🫧", "Деликатное очищение и блеск", None),
    (3, "Маска для волос Repair", "Волосы", 1590, None, "🧖", "Восстановление длины и кончиков", None),
    (4, "Масло для тела", "Тело", 1150, None, "🌼", "Шёлковая текстура с ароматом цветов", None),
    (5, "Сыворотка Glow", "Уход", 1890, 2190, "✨", "Увлажнение и сияющий тон", "−14%"),
    (6, "Массажная щётка", "Аксессуары", 690, None, "🪮", "Нежный массаж кожи головы", None),
]


def init_db() -> None:
    """Создаёт таблицы и заполняет каталоги при первом запуске."""
    db.executescript(SCHEMA)
    if not db.execute("select 1 from services").fetchone():
        db.executemany(
            "insert into services(name,duration,price) values(?,?,?)",
            SEED_SERVICES,
        )
    if not db.execute("select 1 from products").fetchone():
        db.executemany(
            "insert into products(id,name,category,price,old_price,emoji,description,sale) "
            "values(?,?,?,?,?,?,?,?)",
            SEED_PRODUCTS,
        )
    db.commit()
