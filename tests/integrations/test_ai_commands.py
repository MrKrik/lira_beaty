import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from lira_beaty.integrations import ai_commands

try:
    from tests._pg import TestDatabase, run
    from tests._state import use_memory_state
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run
    from _state import use_memory_state


CATALOG_SQL = (
    "insert into products(id, name, category, price, old_price, emoji, description, sale, active) values "
    "(1, 'Кабель', 'электроника', 300, null, '🔌', 'Кабель USB', null, 1)",
    "insert into products(id, name, category, price, old_price, emoji, description, sale, active) values "
    "(2, 'Стол', 'мебель', 5000, null, '🪑', 'Стол', null, 1)",
    "insert into products(id, name, category, price, old_price, emoji, description, sale, active) values "
    "(3, 'Старый крем', 'красота и уход', 700, null, '🧴', 'Крем', null, 0)",
    "insert into products(id, name, category, price, old_price, emoji, description, sale, active) values "
    "(4, 'Маникюр', 'красота и уход', 2500, null, '💅', 'Набор', null, 1)",
    "insert into services(id, name, duration, price, category, active) values "
    "(1, 'Маникюр', 90, 2800, 'ногти', 1)",
    "insert into services(id, name, duration, price, category, active) values "
    "(2, 'Ремонт ноутбуков', 60, 2000, 'ремонт и обслуживание', 1)",
    "insert into services(id, name, duration, price, category, active) values "
    "(3, 'Стрижка', 60, 2500, 'волосы', 0)",
    # Пара почти одинаковых названий, как в реальной базе.
    "insert into services(id, name, duration, price, category, active) values "
    "(4, 'Маникюр + покрытие', 90, 3000, 'ногти', 1)",
    "insert into services(id, name, duration, price, category, active) values "
    "(5, 'маникюр с покрытием', 60, 2000, 'красота и здоровье', 0)",
)


def seed_catalog(db: TestDatabase) -> None:
    db.seed(*CATALOG_SQL)


def apply(parsed: dict) -> dict:
    return run(ai_commands.apply_command(parsed))


class CatalogTestCase(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        seed_catalog(self.db)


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


class ParseCommandTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.prompt_patcher = patch.object(
            ai_commands, "_build_prompt_sync", return_value="sys"
        )
        self.prompt_patcher.start()
        self.addCleanup(self.prompt_patcher.stop)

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


class ApplyCommandTests(CatalogTestCase):
    def rows(self, table="products"):
        return self.db.rows(f"select * from {table} order by id")

    def test_publish_creates_product_with_category(self):
        result = apply(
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
        row = self.db.one("select * from products where name='Наушники'")
        self.assertIsNotNone(row)
        self.assertEqual(row["price"], 1500)
        self.assertEqual(row["category"], "красота и уход")
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["description"], "")

    def test_publish_creates_service_with_category(self):
        result = apply(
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
        row = self.db.one("select * from services where name='Педикюр'")
        self.assertIsNotNone(row)
        self.assertEqual(row["price"], 3200)
        self.assertEqual(row["category"], "красота и здоровье")
        self.assertEqual(row["duration"], ai_commands.DEFAULT_SERVICE_DURATION)
        self.assertEqual(row["active"], 1)

    def test_publish_reactivates_existing_product(self):
        result = apply(
            {
                "action": "publish",
                "item_type": "product",
                "category": "красота и уход",
                "name": "старый крем",
                "price": 900,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from products where name='Старый крем'")
        self.assertEqual(row["price"], 900)
        self.assertEqual(row["active"], 1)

    def test_publish_reactivates_existing_service(self):
        result = apply(
            {
                "action": "publish",
                "item_type": "service",
                "category": "волосы",
                "name": "Стрижка",
                "price": 2700,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from services where name='Стрижка'")
        self.assertEqual(row["price"], 2700)
        self.assertEqual(row["active"], 1)

    def test_publish_reuses_active_duplicate_instead_of_creating_new(self):
        """«маникюр с покрытием» не должен создавать второй маникюр."""
        before = len(self.rows("services"))
        result = apply(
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
        row = self.db.one(
            "select * from services where id=:id", {"id": result["item_id"]}
        )
        self.assertEqual(row["name"], "Маникюр + покрытие")
        self.assertEqual(row["price"], 2500)
        self.assertEqual(row["active"], 1)
        # Категорию существующей позиции не перезаписываем при нечётком совпадении.
        self.assertEqual(row["category"], "ногти")
        self.assertIn("сопоставлено", result["message"])

        old = self.db.one("select * from services where name='маникюр с покрытием'")
        self.assertEqual(old["active"], 0)

    def test_fuzzy_matches_other_word_order(self):
        result = apply(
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
        row = self.db.one("select * from services where id=4")
        self.assertEqual(row["price"], 3300)
        # Приблизительное совпадение не переносит позицию в другую категорию.
        self.assertEqual(row["category"], "ногти")
        self.assertIn("сопоставлено", result["message"])

    def test_fuzzy_matches_partial_service_name(self):
        result = apply(
            {
                "action": "update",
                "item_type": "service",
                "category": "другое",
                "name": "ремонт",
                "price": 2100,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from services where name='Ремонт ноутбуков'")
        self.assertEqual(row["price"], 2100)

    def test_unrelated_name_is_not_matched(self):
        result = apply(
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
        result = apply(
            {
                "action": "update",
                "item_type": "product",
                "category": "кабели",
                "name": "кабель",
                "price": 350,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from products where name='Кабель'")
        self.assertEqual(row["price"], 350)
        self.assertEqual(row["category"], "кабели")

    def test_update_changes_service_price(self):
        result = apply(
            {
                "action": "update",
                "item_type": "service",
                "category": "ремонт и обслуживание",
                "name": "ремонт ноутбуков",
                "price": 1500,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from services where name='Ремонт ноутбуков'")
        self.assertEqual(row["price"], 1500)

    def test_delete_deactivates_product(self):
        result = apply(
            {
                "action": "delete",
                "item_type": "product",
                "category": "мебель",
                "name": "Стол",
                "price": 0,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from products where name='Стол'")
        self.assertEqual(row["active"], 0)

    def test_delete_deactivates_service(self):
        result = apply(
            {
                "action": "delete",
                "item_type": "service",
                "category": "ногти",
                "name": "Маникюр",
                "price": 0,
            }
        )
        self.assertTrue(result["ok"], result)
        row = self.db.one("select * from services where name='Маникюр'")
        self.assertEqual(row["active"], 0)

    def test_unknown_item_type_inferred_from_single_match(self):
        result = apply(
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
        result = apply(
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
        service = self.db.one("select * from services where name='Маникюр'")
        product = self.db.one("select * from products where name='Маникюр'")
        self.assertEqual(service["price"], 3000)
        self.assertEqual(product["price"], 2500)

    def test_ambiguous_without_category_changes_nothing(self):
        before = self.rows()
        result = apply(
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
        self.assertEqual(self.rows(), before)

    def test_unknown_action_changes_nothing(self):
        before = self.rows()
        result = apply(
            {
                "action": "unknown",
                "item_type": "product",
                "category": "мебель",
                "name": "Стол",
                "price": 0,
            }
        )
        self.assertFalse(result["ok"])
        self.assertEqual(self.rows(), before)

    def test_missing_product_is_not_created(self):
        result = apply(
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
        result = apply(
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
    def setUp(self):
        self.store = use_memory_state(self)

    def test_pending_lifecycle(self):
        parsed = {
            "action": "publish",
            "item_type": "service",
            "category": "ногти",
            "name": "Тест",
            "price": 100,
        }
        pending_id = run(
            ai_commands.create_pending(parsed, source="web", text="тест")
        )
        self.assertEqual(
            run(ai_commands.get_pending(pending_id))["parsed"], parsed
        )
        self.assertIsNotNone(run(ai_commands.pop_pending(pending_id)))
        self.assertIsNone(run(ai_commands.get_pending(pending_id)))

    def test_cancel_removes_pending(self):
        pending_id = run(
            ai_commands.create_pending(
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
        )
        self.assertTrue(run(ai_commands.cancel_pending(pending_id)))
        self.assertFalse(run(ai_commands.cancel_pending(pending_id)))


class OllamaClientPoolTests(unittest.TestCase):
    """Общий клиент Ollama: пул соединений и явные таймауты."""

    def setUp(self):
        ai_commands.close_ollama()
        self.addCleanup(ai_commands.close_ollama)

    def test_client_is_reused_with_pool_and_timeouts(self):
        calls = []
        payload = {
            "action": "publish",
            "item_type": "product",
            "category": "мебель",
            "name": "стол",
            "price": 10,
        }

        class FakeOllama:
            def Client(self, **kwargs):  # noqa: N802 - имитация ollama.Client
                calls.append(kwargs)

                class Client:
                    def chat(self, **chat_kwargs):
                        return SimpleNamespace(
                            message=SimpleNamespace(content=json.dumps(payload))
                        )

                return Client()

        with patch.object(ai_commands, "ollama", FakeOllama()):
            ai_commands.parse_command("выложи стол", system_prompt="sys")
            ai_commands.parse_command("выложи стол", system_prompt="sys")

        self.assertEqual(len(calls), 1)
        timeout = calls[0]["timeout"]
        self.assertIsInstance(timeout, httpx.Timeout)
        self.assertEqual(timeout.read, ai_commands.OLLAMA_TIMEOUT)
        self.assertEqual(timeout.connect, ai_commands.OLLAMA_CONNECT_TIMEOUT)
        limits = calls[0]["limits"]
        self.assertIsInstance(limits, httpx.Limits)
        self.assertEqual(
            limits.max_connections, ai_commands.OLLAMA_POOL_SIZE
        )
        self.assertGreaterEqual(limits.max_keepalive_connections, 1)

    def test_check_ollama_uses_shared_client(self):
        calls = []

        class FakeOllama:
            def Client(self, **kwargs):  # noqa: N802 - имитация ollama.Client
                calls.append(kwargs)

                class Client:
                    def list(self):
                        return SimpleNamespace(
                            models=[
                                SimpleNamespace(model=ai_commands.OLLAMA_MODEL)
                            ]
                        )

                return Client()

        with patch.object(ai_commands, "ollama", FakeOllama()):
            first = ai_commands.check_ollama()
            second = ai_commands.check_ollama()

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(len(calls), 1)


class MatchingImprovementTests(CatalogTestCase):
    def add_product(self, name, category, price, active=1):
        return self.db.scalar(
            "insert into products(name, category, price, old_price, emoji, "
            "description, sale, active) values (:name, :category, :price, "
            "null, '🛍️', '', null, :active) returning id",
            {
                "name": name,
                "category": category,
                "price": price,
                "active": active,
            },
        )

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
        result = apply(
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
        row = self.db.one("select * from services where id=1")
        self.assertEqual(row["price"], 3100)

    def test_category_boost_breaks_tie_for_same_name(self):
        care_id = self.add_product("Крем", "уход", 500)
        face_id = self.add_product("Крем", "лицо", 600)

        # Без категории два одинаковых названия неоднозначны.
        ambiguous = apply(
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
        result = apply(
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
            self.db.one("select price from products where id=:id", {"id": face_id})[
                "price"
            ],
            700,
        )
        self.assertEqual(
            self.db.one("select price from products where id=:id", {"id": care_id})[
                "price"
            ],
            500,
        )

    def test_category_boost_does_not_let_inactive_beat_active(self):
        # У активного «Маникюр + покрытие» (id 4) категория «ногти», а у скрытого
        # «маникюр с покрытием» (id 5) — «красота и здоровье». Запрос с категорией
        # последнего всё равно должен выбрать активную позицию.
        result = apply(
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
        prompt = run(ai_commands.build_system_prompt("добавь крем"))
        self.assertIn("Активные позиции каталога", prompt)
        self.assertIn("Кабель", prompt)
        self.assertIn("электроника", prompt)
        self.assertIn("Маникюр", prompt)
        self.assertNotIn("Стрижка", prompt)  # скрытая услуга не показывается
        self.assertNotIn("Старый крем", prompt)

    def test_catalog_context_limits_and_prefilters(self):
        prompt = run(ai_commands._catalog_context("подними цену на маникюр", limit=2))
        self.assertIn("2 из 6", prompt)
        self.assertIn("Маникюр", prompt)
        self.assertNotIn("Кабель", prompt)

        fallback = run(ai_commands._catalog_context("абракадабра", limit=2))
        self.assertIn("только категории", fallback)
        self.assertIn("электроника", fallback)
        self.assertIn("ногти", fallback)

        empty_ctx = run(ai_commands._catalog_context("крем", limit=100))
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

        system_prompt = run(ai_commands.build_system_prompt("Выложи кабель за 450"))
        with (
            patch.object(ai_commands, "ollama", CapturingOllama()),
            patch.object(
                ai_commands, "_build_prompt_sync", return_value=system_prompt
            ),
        ):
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
        candidates = run(
            ai_commands.find_candidates("unknown", "маникюр", "другое")
        )
        self.assertEqual(candidates[0]["score"], 100)
        self.assertEqual(
            {c["kind"] for c in candidates[:2]}, {"product", "service"}
        )

        by_category = run(
            ai_commands.find_candidates("unknown", "маникюр", "ногти")
        )
        self.assertEqual(by_category[0]["kind"], "service")
        self.assertEqual(by_category[0]["category"], "ногти")

        hidden = run(
            ai_commands.find_candidates("service", "маникюр с покрытием", "другое")
        )
        self.assertTrue(
            any(c["name"] == "маникюр с покрытием" and not c["active"] for c in hidden)
        )

        new_item = run(
            ai_commands.analyze_command(
                {
                    "action": "publish",
                    "item_type": "product",
                    "category": "другое",
                    "name": "Наушники",
                    "price": 1000,
                }
            )
        )
        self.assertTrue(new_item["can_apply"])
        self.assertEqual(new_item["confidence"], 0)
        self.assertEqual(new_item["candidates"], [])

        missing = run(
            ai_commands.analyze_command(
                {
                    "action": "update",
                    "item_type": "service",
                    "category": "другое",
                    "name": "Педикюр",
                    "price": 1000,
                }
            )
        )
        self.assertFalse(missing["can_apply"])
        self.assertEqual(missing["confidence"], 0)

        typo = run(
            ai_commands.analyze_command(
                {
                    "action": "delete",
                    "item_type": "service",
                    "category": "другое",
                    "name": "маникбр",
                    "price": 0,
                }
            )
        )
        self.assertTrue(typo["can_apply"])
        self.assertGreaterEqual(typo["confidence"], ai_commands.MATCH_THRESHOLD)
        self.assertEqual(typo["candidates"][0]["name"], "Маникюр")

        unknown = run(
            ai_commands.analyze_command(
                {
                    "action": "unknown",
                    "item_type": "product",
                    "category": "другое",
                    "name": "Стол",
                    "price": 0,
                }
            )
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
        updated = run(ai_commands.with_candidate(parsed, "service", 4))
        self.assertEqual(updated["item_type"], "service")
        self.assertEqual(updated["name"], "Маникюр + покрытие")
        self.assertEqual(updated["category"], "ногти")
        self.assertEqual(updated["price"], 3100)
        self.assertEqual(parsed["name"], "маникбр")

        with self.assertRaises(ai_commands.AiError):
            run(ai_commands.with_candidate(parsed, "service", 9999))
        with self.assertRaises(ai_commands.AiError):
            run(ai_commands.with_candidate(parsed, "unknown", 1))
        with self.assertRaises(ai_commands.AiError):
            run(ai_commands.with_candidate(parsed, "product", "abc"))


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32


class ImageCommandTests(CatalogTestCase):
    def image_key(self, product_id):
        return self.db.scalar(
            "select image_key from products where id=:id", {"id": product_id}
        )

    def test_parse_keeps_image_action_and_omits_default(self):
        payload = {
            "action": "update",
            "item_type": "product",
            "category": "мебель",
            "name": "стол",
            "price": 0,
            "image_action": "set",
        }
        with patch.object(ai_commands, "ollama", FakeOllama(payload)):
            parsed = ai_commands.parse_command("Замени фото у стола")
        self.assertEqual(parsed, payload)
        self.assertEqual(
            ai_commands.command_label(parsed), "Добавить / заменить изображение"
        )
        parsed_delete = dict(payload, image_action="delete")
        with patch.object(ai_commands, "ollama", FakeOllama(parsed_delete)):
            parsed = ai_commands.parse_command("Удали фото у стола")
        self.assertEqual(parsed["image_action"], "delete")
        self.assertEqual(ai_commands.command_label(parsed), "Удалить изображение")
        self.assertEqual(
            ai_commands.command_label(
                {"action": "update", "price": 900, "image_action": "set"}
            ),
            "Изменить цену и изображение",
        )
        self.assertEqual(
            ai_commands.command_label(
                {"action": "publish", "price": 0, "image_action": "set"}
            ),
            "Опубликовать с изображением",
        )

        no_image = {
            "action": "publish",
            "item_type": "product",
            "category": "мебель",
            "name": "стул",
            "price": 500,
        }
        with patch.object(ai_commands, "ollama", FakeOllama(no_image)):
            parsed = ai_commands.parse_command("Выложи стул за 500")
        self.assertEqual(parsed, no_image)
        self.assertNotIn("image_action", parsed)
        self.assertEqual(ai_commands.command_label(parsed), "Добавить / выложить")

    def test_publish_with_image_sets_key_on_new_product(self):
        parsed = {
            "action": "publish",
            "item_type": "product",
            "category": "электроника",
            "name": "Наушники",
            "price": 1500,
            "image_action": "set",
        }
        delete = AsyncMock()
        with patch.object(ai_commands.storage, "delete_image_quiet", delete):
            result = run(
                ai_commands.apply_command(
                    parsed,
                    image_key="pending/abc.jpg",
                    image_content_type="image/jpeg",
                )
            )
        self.assertTrue(result["ok"], result)
        self.assertIn("Изображение добавлено", result["message"])
        self.assertEqual(self.image_key(result["item_id"]), "pending/abc.jpg")
        delete.assert_not_awaited()

    def test_publish_reactivates_product_with_new_image_and_cleans_old(self):
        self.db.execute(
            "update products set image_key='products/3/old.jpg' where id=3"
        )
        parsed = {
            "action": "publish",
            "item_type": "product",
            "category": "красота и уход",
            "name": "Старый крем",
            "price": 700,
            "image_action": "set",
        }
        delete = AsyncMock()
        with patch.object(ai_commands.storage, "delete_image_quiet", delete):
            result = run(
                ai_commands.apply_command(
                    parsed, image_key="pending/new.jpg", image_content_type="image/jpeg"
                )
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item_id"], 3)
        self.assertIn("Изображение заменено", result["message"])
        row = self.db.one("select image_key, active from products where id=3")
        self.assertEqual(row["image_key"], "pending/new.jpg")
        self.assertEqual(row["active"], 1)
        delete.assert_awaited_once_with("products/3/old.jpg")

    def test_image_only_update_replaces_image_and_keeps_price(self):
        self.db.execute(
            "update products set image_key='products/1/old.jpg' where id=1"
        )
        parsed = {
            "action": "update",
            "item_type": "product",
            "category": "другое",
            "name": "кабель",
            "price": 0,
            "image_action": "set",
        }
        analysis = run(ai_commands.analyze_command(parsed))
        self.assertTrue(analysis["can_apply"])
        delete = AsyncMock()
        with patch.object(ai_commands.storage, "delete_image_quiet", delete):
            result = run(
                ai_commands.apply_command(
                    parsed, image_key="pending/new.png", image_content_type="image/png"
                )
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["message"], "Изображение товара «Кабель» заменено."
        )
        row = self.db.one("select price, active, image_key from products where id=1")
        self.assertEqual(row["price"], 300)
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["image_key"], "pending/new.png")
        delete.assert_awaited_once_with("products/1/old.jpg")

    def test_image_delete_clears_key_and_removes_object(self):
        self.db.execute(
            "update products set image_key='products/2/old.jpg' where id=2"
        )
        parsed = {
            "action": "update",
            "item_type": "product",
            "category": "другое",
            "name": "стол",
            "price": 0,
            "image_action": "delete",
        }
        delete = AsyncMock()
        with patch.object(ai_commands.storage, "delete_image_quiet", delete):
            result = run(ai_commands.apply_command(parsed))
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            result["message"], "Изображение товара «Стол» удалено."
        )
        row = self.db.one("select active, price, image_key from products where id=2")
        self.assertIsNone(row["image_key"])
        self.assertEqual(row["active"], 1)
        self.assertEqual(row["price"], 5000)
        delete.assert_awaited_once_with("products/2/old.jpg")
        self.assertFalse(
            ai_commands.image_key_consumed(parsed, result),
            "удаление картинки не расходует новый ключ",
        )

    def test_image_delete_without_existing_image_is_ok(self):
        parsed = {
            "action": "update",
            "item_type": "product",
            "category": "другое",
            "name": "стол",
            "price": 0,
            "image_action": "delete",
        }
        delete = AsyncMock()
        with patch.object(ai_commands.storage, "delete_image_quiet", delete):
            result = run(ai_commands.apply_command(parsed))
        self.assertTrue(result["ok"], result)
        self.assertIn("уже нет изображения", result["message"])
        delete.assert_not_awaited()

    def test_image_set_requires_key(self):
        parsed = {
            "action": "update",
            "item_type": "product",
            "category": "другое",
            "name": "стол",
            "price": 0,
            "image_action": "set",
        }
        result = run(ai_commands.apply_command(parsed))
        self.assertFalse(result["ok"])
        self.assertIn("не приложено изображение", result["message"])
        self.assertIsNone(self.image_key(2))

    def test_image_actions_rejected_for_services(self):
        for image_action in ("set", "delete"):
            parsed = {
                "action": "update",
                "item_type": "service",
                "category": "волосы",
                "name": "Стрижка",
                "price": 0,
                "image_action": image_action,
            }
            analysis = run(ai_commands.analyze_command(parsed))
            self.assertFalse(analysis["can_apply"])
            result = run(
                ai_commands.apply_command(parsed, image_key="pending/x.jpg")
            )
            self.assertFalse(result["ok"])
            self.assertIn("только у товаров", result["message"])
            self.assertEqual(
                self.db.scalar("select price from services where id=3"), 2500
            )

    def test_image_key_consumed_cases(self):
        ok = {"ok": True, "action": "update"}
        set_parsed = {"action": "update", "image_action": "set"}
        self.assertTrue(ai_commands.image_key_consumed(set_parsed, ok))
        self.assertTrue(
            ai_commands.image_key_consumed(
                {"action": "publish", "image_action": "set"},
                {"ok": True, "action": "publish"},
            )
        )
        # Модель вернула unknown, но с названием — apply трактует как update.
        self.assertTrue(
            ai_commands.image_key_consumed(
                {
                    "action": "unknown",
                    "name": "Крем",
                    "image_action": "set",
                },
                ok,
            )
        )
        self.assertFalse(
            ai_commands.image_key_consumed(
                {"action": "delete", "image_action": "set"},
                {"ok": True, "action": "delete"},
            )
        )
        self.assertFalse(
            ai_commands.image_key_consumed(
                set_parsed, {"ok": False, "action": "update"}
            )
        )
        self.assertFalse(
            ai_commands.image_key_consumed(
                {"action": "update", "image_action": "delete"},
                {"ok": True, "action": "update"},
            )
        )
        self.assertFalse(ai_commands.image_key_consumed(set_parsed, None))

    def test_store_image_temp_validates_and_uploads_to_pending(self):
        upload = AsyncMock(return_value="pending/x.jpg")
        with patch.object(ai_commands.storage, "upload_image", upload):
            key, content_type = run(ai_commands.store_image_temp(JPEG))
        self.assertRegex(key, r"^pending/[0-9a-f]{32}\.jpg$")
        self.assertEqual(content_type, "image/jpeg")
        upload.assert_awaited_once_with(key, JPEG, "image/jpeg")

        with self.assertRaises(ai_commands.storage.ImageValidationError):
            run(ai_commands.store_image_temp(b"not an image"))
        with patch.object(ai_commands.storage.config, "MAX_PRODUCT_IMAGE_BYTES", 8):
            with self.assertRaises(ai_commands.storage.ImageTooLarge):
                run(ai_commands.store_image_temp(JPEG))
        with patch.object(
            ai_commands.storage,
            "upload_image",
            AsyncMock(side_effect=ai_commands.storage.StorageUnavailable("down")),
        ):
            with self.assertRaises(ai_commands.storage.StorageUnavailable):
                run(ai_commands.store_image_temp(JPEG))

    def test_pending_keeps_image_key_and_content_type(self):
        use_memory_state(self)
        pending_id = run(
            ai_commands.create_pending(
                {"action": "update", "item_type": "product", "name": "Стол"},
                source="web",
                text="замени фото",
                image_key="pending/abc.jpg",
                image_content_type="image/jpeg",
            )
        )
        item = run(ai_commands.get_pending(pending_id))
        self.assertEqual(item["image_key"], "pending/abc.jpg")
        self.assertEqual(item["image_content_type"], "image/jpeg")

        plain_id = run(
            ai_commands.create_pending(
                {"action": "publish", "item_type": "product", "name": "Стол"},
                source="web",
                text="добавь стол",
            )
        )
        plain = run(ai_commands.get_pending(plain_id))
        self.assertNotIn("image_key", plain)
        self.assertNotIn("image_content_type", plain)


if __name__ == "__main__":
    unittest.main()
