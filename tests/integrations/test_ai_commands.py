import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lira_beaty.integrations import ai_commands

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
    def setUp(self):
        self.database = make_db()
        self.patcher = patch.object(ai_commands, "db", self.database)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.database.close()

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


class MatchingImprovementTests(unittest.TestCase):
    def setUp(self):
        self.database = make_db()
        self.patcher = patch.object(ai_commands, "db", self.database)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.database.close()

    def add_product(self, name, category, price, active=1):
        cursor = self.database.execute(
            "insert into products(name,category,price,old_price,emoji,description,sale,active) "
            "values(?,?,?,?,?,?,?,?)",
            (name, category, price, None, "🛍️", "", None, active),
        )
        self.database.commit()
        return cursor.lastrowid

    def test_lemmatization_handles_beglye_glasnye_and_padezhi(self):
        self.assertEqual(ai_commands._lemma("стрижек"), ai_commands._lemma("стрижка"))
        self.assertEqual(ai_commands._lemma("покрытием"), ai_commands._lemma("покрытие"))
        self.assertEqual(
            ai_commands._tokens("маникюр с покрытием"),
            ai_commands._tokens("маникюр + покрытием"),
        )

    def test_lemmatization_falls_back_to_stem_without_pymorphy(self):
        with patch.object(ai_commands, "_morph", None):
            ai_commands._lemma.cache_clear()
            try:
                self.assertEqual(
                    ai_commands._lemma("покрытием"), ai_commands._stem("покрытием")
                )
            finally:
                ai_commands._lemma.cache_clear()

    def test_character_similarity_catches_typos(self):
        self.assertGreaterEqual(
            ai_commands._match_score("маникбр", "Маникюр"),
            ai_commands.MATCH_THRESHOLD,
        )
        self.assertGreaterEqual(
            ai_commands._match_score("крм", "Крем"),
            ai_commands.MATCH_THRESHOLD,
        )
        self.assertEqual(ai_commands._match_score("педикюр", "Маникюр"), 0)
        self.assertEqual(
            ai_commands._match_score("маникюр с покрытием", "маникюр + покрытие"),
            95,
        )
        self.assertEqual(
            ai_commands._match_score("массаж", "массаж спины"), 90
        )

    def test_typo_matches_existing_service(self):
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "другое",
                "name": "маникбр",
                "price": 3100,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_id"], 1)
        row = self.database.execute(
            "select * from services where id=1"
        ).fetchone()
        self.assertEqual(row["price"], 3100)

    def test_category_boost_breaks_tie_for_same_name(self):
        care_id = self.add_product("Крем", "уход", 500)
        face_id = self.add_product("Крем", "лицо", 600)

        # Без категории два одинаковых названия неоднозначны.
        ambiguous = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "product",
                "category": "другое",
                "name": "Крем",
                "price": 900,
            }
        )
        self.assertFalse(ambiguous["ok"])
        self.assertIn("несколько вариантов", ambiguous["message"])

        # Категория выбирает нужную позицию.
        result = ai_commands.apply_command(
            {
                "action": "update",
                "item_type": "product",
                "category": "лицо",
                "name": "Крем",
                "price": 700,
            }
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_id"], face_id)
        self.assertEqual(
            self.database.execute(
                "select price from products where id=?", (face_id,)
            ).fetchone()["price"],
            700,
        )
        self.assertEqual(
            self.database.execute(
                "select price from products where id=?", (care_id,)
            ).fetchone()["price"],
            500,
        )

    def test_category_boost_does_not_let_inactive_beat_active(self):
        # У активного «Маникюр + покрытие» (id 4) категория «ногти», а у скрытого
        # «маникюр с покрытием» (id 5) — «красота и здоровье». Запрос с категорией
        # последнего всё равно должен выбрать активную позицию.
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

    def test_system_prompt_contains_active_catalog(self):
        prompt = ai_commands.build_system_prompt("добавь крем")
        self.assertIn("Активные позиции каталога", prompt)
        self.assertIn("Кабель", prompt)
        self.assertIn("электроника", prompt)
        self.assertIn("Маникюр", prompt)
        self.assertNotIn("Стрижка", prompt)  # скрытая услуга не показывается
        self.assertNotIn("Старый крем", prompt)

    def test_catalog_context_limits_and_prefilters(self):
        prompt = ai_commands._catalog_context("подними цену на маникюр", limit=2)
        self.assertIn("2 из 6", prompt)
        self.assertIn("Маникюр", prompt)
        self.assertNotIn("Кабель", prompt)

        fallback = ai_commands._catalog_context("абракадабра", limit=2)
        self.assertIn("только категории", fallback)
        self.assertIn("электроника", fallback)
        self.assertIn("ногти", fallback)

        empty_ctx = ai_commands._catalog_context("крем", limit=100)
        self.assertIn("6", empty_ctx)

    def test_parse_command_sends_catalog_prompt_and_schema(self):
        payload = {
            "action": "publish",
            "item_type": "product",
            "category": "электроника",
            "name": "кабель",
            "price": 450,
        }
        seen = {}

        class CapturingOllama:
            def Client(self, **kwargs):  # noqa: N802
                class Client:
                    def chat(self, **inner):
                        seen.update(inner)
                        return SimpleNamespace(
                            message=SimpleNamespace(content=json.dumps(payload))
                        )

                return Client()

        with patch.object(ai_commands, "ollama", CapturingOllama()):
            parsed = ai_commands.parse_command("Выложи кабель за 450")

        self.assertEqual(parsed, payload)
        system = seen["messages"][0]["content"]
        self.assertIn("Кабель", system)
        self.assertIn("Правила выбора name", system)
        self.assertEqual(seen["messages"][1]["content"], "Выложи кабель за 450")
        schema = seen["format"]
        self.assertIn("maxLength", schema["properties"]["name"])
        self.assertIn("maximum", schema["properties"]["price"])

    def test_parse_recovers_long_fields_and_negative_price(self):
        payload = {
            "action": "publish",
            "item_type": "product",
            "category": "x" * 100,
            "name": "К" * 150,
            "price": -5,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            parsed = ai_commands.parse_command("что-то", system_prompt="sys")

        self.assertEqual(len(parsed["name"]), 120)
        self.assertEqual(len(parsed["category"]), 64)
        self.assertEqual(parsed["price"], 0)

    def test_find_candidates_and_analysis(self):
        candidates = ai_commands.find_candidates("unknown", "маникюр", "другое")
        self.assertEqual(candidates[0]["score"], 100)
        self.assertEqual(
            {c["kind"] for c in candidates[:2]}, {"product", "service"}
        )

        by_category = ai_commands.find_candidates("unknown", "маникюр", "ногти")
        self.assertEqual(by_category[0]["kind"], "service")
        self.assertEqual(by_category[0]["category"], "ногти")

        hidden = ai_commands.find_candidates(
            "service", "маникюр с покрытием", "другое"
        )
        self.assertTrue(
            any(c["name"] == "маникюр с покрытием" and not c["active"] for c in hidden)
        )

        new_item = ai_commands.analyze_command(
            {
                "action": "publish",
                "item_type": "product",
                "category": "другое",
                "name": "Наушники",
                "price": 1000,
            }
        )
        self.assertTrue(new_item["can_apply"])
        self.assertEqual(new_item["confidence"], 0)
        self.assertEqual(new_item["candidates"], [])

        missing = ai_commands.analyze_command(
            {
                "action": "update",
                "item_type": "service",
                "category": "другое",
                "name": "Педикюр",
                "price": 1000,
            }
        )
        self.assertFalse(missing["can_apply"])
        self.assertEqual(missing["confidence"], 0)

        typo = ai_commands.analyze_command(
            {
                "action": "delete",
                "item_type": "service",
                "category": "другое",
                "name": "маникбр",
                "price": 0,
            }
        )
        self.assertTrue(typo["can_apply"])
        self.assertGreaterEqual(typo["confidence"], ai_commands.MATCH_THRESHOLD)
        self.assertEqual(typo["candidates"][0]["name"], "Маникюр")

        unknown = ai_commands.analyze_command(
            {
                "action": "unknown",
                "item_type": "product",
                "category": "другое",
                "name": "Стол",
                "price": 0,
            }
        )
        self.assertFalse(unknown["can_apply"])

    def test_with_candidate_overrides_command(self):
        parsed = {
            "action": "update",
            "item_type": "unknown",
            "category": "другое",
            "name": "маникбр",
            "price": 3100,
        }
        updated = ai_commands.with_candidate(parsed, "service", 4)
        self.assertEqual(updated["item_type"], "service")
        self.assertEqual(updated["name"], "Маникюр + покрытие")
        self.assertEqual(updated["category"], "ногти")
        self.assertEqual(updated["price"], 3100)
        self.assertEqual(parsed["name"], "маникбр")

        with self.assertRaises(ai_commands.AiError):
            ai_commands.with_candidate(parsed, "service", 9999)
        with self.assertRaises(ai_commands.AiError):
            ai_commands.with_candidate(parsed, "unknown", 1)
        with self.assertRaises(ai_commands.AiError):
            ai_commands.with_candidate(parsed, "product", "abc")


if __name__ == "__main__":
    unittest.main()
