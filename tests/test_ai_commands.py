import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ai_commands

SCHEMA = """
create table products(
    id integer primary key, name text not null, category text not null, price int not null,
    old_price int, emoji text not null, description text not null, sale text,
    active int not null default 1
);
create table services(
    id integer primary key, name text not null, duration int not null default 60,
    price int not null default 0, category text not null default 'другое',
    active int not null default 1
);
"""


def make_db():
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.executescript(SCHEMA)
    database.executemany(
        "insert into products(name,category,price,old_price,emoji,description,sale,active) "
        "values(?,?,?,?,?,?,?,?)",
        [
            ("Кабель", "электроника", 300, None, "🔌", "Кабель USB", None, 1),
            ("Стол", "мебель", 5000, None, "🪑", "Стол", None, 1),
            ("Старый крем", "красота и уход", 700, None, "🧴", "Крем", None, 0),
            ("Маникюр", "красота и уход", 2500, None, "💅", "Набор", None, 1),
        ],
    )
    database.executemany(
        "insert into services(name,duration,price,category,active) values(?,?,?,?,?)",
        [
            ("Маникюр", 90, 2800, "ногти", 1),
            ("Ремонт ноутбуков", 60, 2000, "ремонт и обслуживание", 1),
            ("Стрижка", 60, 2500, "волосы", 0),
            # Пара почти одинаковых названий, как в реальной базе.
            ("Маникюр + покрытие", 90, 3000, "ногти", 1),
            ("маникюр с покрытием", 60, 2000, "красота и здоровье", 0),
        ],
    )
    database.commit()
    return database


class FakeOllama:
    def __init__(self, payload):
        self.payload = payload

    def Client(self, **kwargs):  # noqa: N802 - имитация ollama.Client
        payload = self.payload

        class Client:
            def chat(self, **kwargs):
                content = payload if isinstance(payload, str) else json.dumps(payload)
                return SimpleNamespace(message=SimpleNamespace(content=content))

        return Client()


class ParseCommandTests(unittest.TestCase):
    def test_parses_product_json(self):
        payload = {
            "action": "publish",
            "item_type": "product",
            "category": "электроника",
            "name": "наушники",
            "price": 1500,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            parsed = ai_commands.parse_command("Выложи наушники за 1500")
        self.assertEqual(parsed, payload)

    def test_parses_service_json(self):
        payload = {
            "action": "publish",
            "item_type": "service",
            "category": "красота и здоровье",
            "name": "маникюр с покрытием",
            "price": 2000,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            parsed = ai_commands.parse_command("Добавь услугу маникюр с покрытием за 2000")
        self.assertEqual(parsed["item_type"], "service")
        self.assertEqual(parsed["category"], "красота и здоровье")

    def test_invalid_json_raises(self):
        with patch.object(ai_commands, "ollama", FakeOllama("не json")):
            with self.assertRaises(ai_commands.AiParseError):
                ai_commands.parse_command("что-то")

    def test_invalid_action_raises(self):
        payload = {
            "action": "sell",
            "item_type": "product",
            "category": "мебель",
            "name": "стол",
            "price": 10,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            with self.assertRaises(ai_commands.AiParseError):
                ai_commands.parse_command("продай стол")

    def test_invalid_item_type_raises(self):
        payload = {
            "action": "publish",
            "item_type": "thing",
            "category": "мебель",
            "name": "стол",
            "price": 10,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            with self.assertRaises(ai_commands.AiParseError):
                ai_commands.parse_command("выложи стол")

    def test_empty_text_raises(self):
        with self.assertRaises(ai_commands.AiParseError):
            ai_commands.parse_command("   ")

    def test_missing_package_reports_unavailable(self):
        with patch.object(ai_commands, "ollama", None):
            with self.assertRaises(ai_commands.AiUnavailable):
                ai_commands.parse_command("Выложи кабель за 500")


class ApplyCommandTests(unittest.TestCase):
    def setUp(self):
        self.database = make_db()
        self.patcher = patch.object(ai_commands, "db", self.database)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.database.close()

    def rows(self, table="products"):
        return self.database.execute(
            f"select * from {table} order by id"
        ).fetchall()

    def test_publish_creates_product_with_category(self):
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "product",
                "category": "Красота и уход",
                "name": "Наушники",
                "price": 1500,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_type"], "product")
        self.assertEqual(result["category"], "красота и уход")
        row = self.database.execute(
            "select * from products where name='Наушники'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["price"], 1500)
        self.assertEqual(row["category"], "красота и уход")
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["description"], "")

    def test_publish_creates_service_with_category(self):
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "service",
                "category": "Красота и здоровье",
                "name": "Педикюр",
                "price": 3200,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_type"], "service")
        row = self.database.execute(
            "select * from services where name='Педикюр'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["price"], 3200)
        self.assertEqual(row["category"], "красота и здоровье")
        self.assertEqual(row["duration"], ai_commands.DEFAULT_SERVICE_DURATION)
        self.assertEqual(row["active"], 1)

    def test_publish_reactivates_existing_product(self):
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "product",
                "category": "красота и уход",
                "name": "старый крем",
                "price": 900,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Старый крем'"
        ).fetchone()
        self.assertEqual(row["price"], 900)
        self.assertEqual(row["active"], 1)

    def test_publish_reactivates_existing_service(self):
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "service",
                "category": "волосы",
                "name": "Стрижка",
                "price": 2700,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from services where name='Стрижка'"
        ).fetchone()
        self.assertEqual(row["price"], 2700)
        self.assertEqual(row["active"], 1)

    def test_publish_reuses_active_duplicate_instead_of_creating_new(self):
        """«маникюр с покрытием» не должен создавать второй маникюр."""
        before = len(self.rows("services"))
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "service",
                "category": "красота и здоровье",
                "name": "маникюр с покрытием",
                "price": 2500,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(self.rows("services")), before)
        row = self.database.execute(
            "select * from services where id=?", (result["item_id"],)
        ).fetchone()
        self.assertEqual(row["name"], "Маникюр + покрытие")
        self.assertEqual(row["price"], 2500)
        self.assertEqual(row["active"], 1)
        # Категорию существующей позиции не перезаписываем при нечётком совпадении.
        self.assertEqual(row["category"], "ногти")
        self.assertIn("сопоставлено", result["message"])

        old = self.database.execute(
            "select * from services where name='маникюр с покрытием'"
        ).fetchone()
        self.assertEqual(old["active"], 0)

    def test_fuzzy_matches_other_word_order(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "красота и здоровье",
                "name": "покрытие маникюр",
                "price": 3300,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_id"], 4)
        row = self.database.execute(
            "select * from services where id=4"
        ).fetchone()
        self.assertEqual(row["price"], 3300)
        # Приблизительное совпадение не переносит позицию в другую категорию.
        self.assertEqual(row["category"], "ногти")
        self.assertIn("сопоставлено", result["message"])

    def test_fuzzy_matches_partial_service_name(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "другое",
                "name": "ремонт",
                "price": 2100,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from services where name='Ремонт ноутбуков'"
        ).fetchone()
        self.assertEqual(row["price"], 2100)

    def test_unrelated_name_is_not_matched(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "другое",
                "name": "Педикюр",
                "price": 1500,
            }
        )
        self.assertFalse(result["ok"])
        self.assertIn("не найдена", result["message"])

    def test_update_changes_product_price_and_category(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "product",
                "category": "кабели",
                "name": "кабель",
                "price": 350,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Кабель'"
        ).fetchone()
        self.assertEqual(row["price"], 350)
        self.assertEqual(row["category"], "кабели")

    def test_update_changes_service_price(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "ремонт и обслуживание",
                "name": "ремонт ноутбуков",
                "price": 1500,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from services where name='Ремонт ноутбуков'"
        ).fetchone()
        self.assertEqual(row["price"], 1500)

    def test_delete_deactivates_product(self):
        result = ai_commands.apply_command(
            {
                "action": "delete",
                "item_type": "product",
                "category": "мебель",
                "name": "Стол",
                "price": 0,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Стол'"
        ).fetchone()
        self.assertEqual(row["active"], 0)

    def test_delete_deactivates_service(self):
        result = ai_commands.apply_command(
            {
                "action": "delete",
                "item_type": "service",
                "category": "ногти",
                "name": "Маникюр",
                "price": 0,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from services where name='Маникюр'"
        ).fetchone()
        self.assertEqual(row["active"], 0)

    def test_unknown_item_type_inferred_from_single_match(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "unknown",
                "category": "электроника",
                "name": "кабель",
                "price": 400,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_type"], "product")

    def test_category_disambiguates_product_and_service(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "unknown",
                "category": "ногти",
                "name": "маникюр",
                "price": 3000,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_type"], "service")
        service = self.database.execute(
            "select * from services where name='Маникюр'"
        ).fetchone()
        product = self.database.execute(
            "select * from products where name='Маникюр'"
        ).fetchone()
        self.assertEqual(service["price"], 3000)
        self.assertEqual(product["price"], 2500)

    def test_ambiguous_without_category_changes_nothing(self):
        before = [dict(r) for r in self.rows()]
        result = ai_commands.apply_command(
            {
                "action": "delete",
                "item_type": "unknown",
                "category": "другое",
                "name": "маникюр",
                "price": 0,
            }
        )
        self.assertFalse(result["ok"])
        self.assertIn("несколько вариантов", result["message"])
        self.assertEqual([dict(r) for r in self.rows()], before)

    def test_unknown_action_changes_nothing(self):
        before = [dict(r) for r in self.rows()]
        result = ai_commands.apply_command(
            {
                "action": "unknown",
                "item_type": "product",
                "category": "мебель",
                "name": "Стол",
                "price": 0,
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual([dict(r) for r in self.rows()], before)

    def test_missing_product_is_not_created(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "product",
                "category": "другое",
                "name": "Несуществующий",
                "price": 100,
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.rows()), 4)

    def test_publish_requires_price(self):
        result = ai_commands.apply_command(
            {
                "action": "publish",
                "item_type": "product",
                "category": "другое",
                "name": "Новый товар",
                "price": 0,
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.rows()), 4)


class PendingTests(unittest.TestCase):
    def test_pending_lifecycle(self):
        parsed = {
            "action": "publish",
            "item_type": "service",
            "category": "ногти",
            "name": "Тест",
            "price": 100,
        }
        pending_id = ai_commands.create_pending(parsed, source="web", text="тест")
        self.assertEqual(ai_commands.get_pending(pending_id)["parsed"], parsed)
        self.assertIsNotNone(ai_commands.pop_pending(pending_id))
        self.assertIsNone(ai_commands.get_pending(pending_id))

    def test_cancel_removes_pending(self):
        pending_id = ai_commands.create_pending(
            {
                "action": "delete",
                "item_type": "product",
                "category": "мебель",
                "name": "Стол",
                "price": 0,
            },
            source="telegram",
            user_id=1,
        )
        self.assertTrue(ai_commands.cancel_pending(pending_id))
        self.assertFalse(ai_commands.cancel_pending(pending_id))


if __name__ == "__main__":
    unittest.main()
