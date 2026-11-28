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
"""


def make_db():
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.executescript(SCHEMA)
    database.executemany(
        "insert into products(name,category,price,old_price,emoji,description,sale,active) "
        "values(?,?,?,?,?,?,?,?)",
        [
            ("Кабель", "Прочее", 300, None, "🔌", "Кабель USB", None, 1),
            ("Стол", "Прочее", 5000, None, "🪑", "Стол", None, 1),
            ("Старый крем", "Уход", 700, None, "🧴", "Крем", None, 0),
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
    def test_parses_model_json(self):
        payload = {"action": "publish", "name": "наушники", "price": 1500}
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            parsed = ai_commands.parse_command("Выложи наушники за 1500")
        self.assertEqual(parsed, payload)

    def test_invalid_json_raises(self):
        with patch.object(ai_commands, "ollama", FakeOllama("не json")):
            with self.assertRaises(ai_commands.AiParseError):
                ai_commands.parse_command("что-то")

    def test_invalid_action_raises(self):
        payload = {"action": "sell", "name": "стол", "price": 10}
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            with self.assertRaises(ai_commands.AiParseError):
                ai_commands.parse_command("продай стол")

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

    def rows(self):
        return self.database.execute("select * from products order by id").fetchall()

    def test_publish_creates_product(self):
        result = ai_commands.apply_command(
            {"action": "publish", "name": "Наушники", "price": 1500}
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Наушники'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["price"], 1500)
        self.assertEqual(row["active"], 1)

    def test_publish_reactivates_existing(self):
        result = ai_commands.apply_command(
            {"action": "publish", "name": "старый крем", "price": 900}
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Старый крем'"
        ).fetchone()
        self.assertEqual(row["price"], 900)
        self.assertEqual(row["active"], 1)

    def test_update_changes_price(self):
        result = ai_commands.apply_command(
            {"action": "update", "name": "кабель", "price": 350}
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Кабель'"
        ).fetchone()
        self.assertEqual(row["price"], 350)

    def test_delete_deactivates_product(self):
        result = ai_commands.apply_command(
            {"action": "delete", "name": "Стол", "price": 0}
        )
        self.assertTrue(result["ok"], result)
        row = self.database.execute(
            "select * from products where name='Стол'"
        ).fetchone()
        self.assertEqual(row["active"], 0)

    def test_unknown_action_changes_nothing(self):
        before = [dict(r) for r in self.rows()]
        result = ai_commands.apply_command(
            {"action": "unknown", "name": "Стол", "price": 0}
        )
        self.assertFalse(result["ok"])
        self.assertEqual([dict(r) for r in self.rows()], before)

    def test_missing_product_is_not_created(self):
        result = ai_commands.apply_command(
            {"action": "update", "name": "Несуществующий", "price": 100}
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.rows()), 3)

    def test_publish_requires_price(self):
        result = ai_commands.apply_command(
            {"action": "publish", "name": "Новый товар", "price": 0}
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.rows()), 3)


class PendingTests(unittest.TestCase):
    def test_pending_lifecycle(self):
        parsed = {"action": "publish", "name": "Тест", "price": 100}
        pending_id = ai_commands.create_pending(parsed, source="web", text="тест")
        self.assertEqual(ai_commands.get_pending(pending_id)["parsed"], parsed)
        self.assertIsNotNone(ai_commands.pop_pending(pending_id))
        self.assertIsNone(ai_commands.get_pending(pending_id))

    def test_cancel_removes_pending(self):
        pending_id = ai_commands.create_pending(
            {"action": "delete", "name": "Стол", "price": 0},
            source="telegram",
            user_id=1,
        )
        self.assertTrue(ai_commands.cancel_pending(pending_id))
        self.assertFalse(ai_commands.cancel_pending(pending_id))


if __name__ == "__main__":
    unittest.main()
