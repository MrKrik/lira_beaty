import unittest

from alembic import command
from alembic.config import Config

from lira_beaty.infrastructure import database

try:
    from tests._pg import (
        TABLES,
        TEST_DATABASE_URL,
        execute_sql,
        fetch_all,
        fetch_one,
        fetch_scalar,
        run,
    )
except ImportError:  # discover -s tests
    from _pg import (
        TABLES,
        TEST_DATABASE_URL,
        execute_sql,
        fetch_all,
        fetch_one,
        fetch_scalar,
        run,
    )

APP_TABLES = set(TABLES)
EXPECTED_INDEXES = {
    "idx_services_category",
    "idx_services_active_category",
    "idx_bookings_day",
    "idx_bookings_user_day",
    "idx_products_category",
    "idx_products_active_category",
    "product_orders_user_created",
    "product_order_items_order",
    "uq_product_categories_name_lower",
}


def _alembic_config() -> Config:
    config = Config(str(database.ALEMBIC_INI))
    config.set_main_option("script_location", str(database.ROOT_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    config.attributes["database_url"] = TEST_DATABASE_URL
    return config


def _public_tables() -> set[str]:
    rows = fetch_all(
        "select tablename from pg_tables where schemaname = 'public'"
    )
    return {row["tablename"] for row in rows}


def _public_indexes() -> set[str]:
    rows = fetch_all(
        "select indexname from pg_indexes where schemaname = 'public'"
    )
    return {row["indexname"] for row in rows}


def _clear_tables() -> None:
    execute_sql(
        f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"
    )


class PostgresMigrationTests(unittest.TestCase):
    def setUp(self):
        # Каждый тест начинает с чистой схемы на head.
        database.run_migrations(TEST_DATABASE_URL)
        _clear_tables()

    def tearDown(self):
        # Гарантируем, что тестовая база остаётся на актуальной ревизии.
        database.run_migrations(TEST_DATABASE_URL)
        _clear_tables()

    def test_init_db_applies_migrations_and_seeds_once(self):
        command.downgrade(_alembic_config(), "base")
        self.assertFalse(APP_TABLES & _public_tables())

        run(database.init_db(database_url=TEST_DATABASE_URL))

        tables = _public_tables()
        self.assertTrue(APP_TABLES <= tables)
        self.assertTrue(EXPECTED_INDEXES <= _public_indexes())
        self.assertEqual(
            fetch_scalar("select version_num from alembic_version"),
            "0003_product_categories",
        )
        self.assertEqual(fetch_scalar("select count(*) from services"), 6)
        self.assertEqual(fetch_scalar("select count(*) from products"), 6)
        self.assertGreater(fetch_scalar("select count(*) from product_categories"), 0)

        service = fetch_one(
            "select duration, price, category, active from services "
            "where name = :name",
            {"name": "Маникюр + покрытие"},
        )
        self.assertEqual(
            service,
            {
                "duration": 90,
                "price": 2800,
                "category": "ногти",
                "active": 1,
            },
        )
        product = fetch_one(
            "select category, price, old_price, active from products "
            "where name = :name",
            {"name": "Крем для рук «Шёлк»"},
        )
        self.assertEqual(
            product,
            {
                "category": "Уход",
                "price": 890,
                "old_price": 1090,
                "active": 1,
            },
        )

        # Повторная инициализация не ломает миграцию и не дублирует сиды.
        run(database.init_db(database_url=TEST_DATABASE_URL))
        self.assertEqual(fetch_scalar("select count(*) from services"), 6)
        self.assertEqual(fetch_scalar("select count(*) from products"), 6)
        self.assertEqual(
            fetch_scalar("select version_num from alembic_version"),
            "0003_product_categories",
        )

    def test_seed_defaults_skips_non_empty_catalog(self):
        execute_sql(
            "insert into services(name, duration, price, category, active) "
            "values ('Своя услуга', 45, 1234, 'своё', 1)"
        )

        run(database.init_db(database_url=TEST_DATABASE_URL))
        run(database.init_db(database_url=TEST_DATABASE_URL))

        self.assertEqual(fetch_scalar("select count(*) from services"), 1)
        self.assertEqual(
            fetch_scalar("select count(*) from services where name = 'Своя услуга'"),
            1,
        )
        # Товары заполняются независимо от услуг.
        self.assertEqual(fetch_scalar("select count(*) from products"), 6)

    def test_product_categories_migration_backfills_existing_products(self):
        command.downgrade(_alembic_config(), "0002_product_images")
        execute_sql(
            "insert into products(name, category, price, emoji, description, active) "
            "values ('Крем', ' Уход ', 100, '', '', 1), "
            "('Тоник', 'уход', 200, '', '', 1), "
            "('Без категории', '', 300, '', '', 1)"
        )

        command.upgrade(_alembic_config(), "head")
        rows = fetch_all("select name from product_categories")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"].strip().lower(), "уход")
        self.assertEqual(
            fetch_scalar("select count(*) from products where category = 'Уход'"),
            0,
        )

    def test_downgrade_and_upgrade_roundtrip(self):
        command.downgrade(_alembic_config(), "base")
        self.assertFalse(APP_TABLES & _public_tables())

        command.upgrade(_alembic_config(), "head")
        self.assertTrue(APP_TABLES <= _public_tables())
        self.assertTrue(EXPECTED_INDEXES <= _public_indexes())
        self.assertEqual(
            fetch_scalar("select version_num from alembic_version"),
            "0003_product_categories",
        )


if __name__ == "__main__":
    unittest.main()
