import sqlite3
import unittest
from unittest.mock import patch

from lira_beaty.infrastructure import database


class ServicesMigrationTests(unittest.TestCase):
    def test_old_services_table_gets_category_and_active(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            create table services(
                id integer primary key, name text, duration int, price int
            );
            insert into services values(1, 'Маникюр + покрытие', 90, 2800);
            """
        )

        with patch.object(database, "db", connection):
            database.init_db()
            columns = {
                row["name"]
                for row in connection.execute("pragma table_info(services)")
            }
            self.assertIn("category", columns)
            self.assertIn("active", columns)

            row = connection.execute(
                "select * from services where id=1"
            ).fetchone()
            self.assertEqual(row["category"], "ногти")
            self.assertEqual(row["active"], 1)

            # Повторная инициализация не должна ломать миграцию.
            database.init_db()
            row = connection.execute(
                "select * from services where id=1"
            ).fetchone()
            self.assertEqual(row["category"], "ногти")

        connection.close()


if __name__ == "__main__":
    unittest.main()
