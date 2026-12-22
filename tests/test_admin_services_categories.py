import importlib
import json
import unittest

from lira_beaty.admin import create_admin_app

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run

services = importlib.import_module("lira_beaty.admin.services")
categories = importlib.import_module("lira_beaty.admin.categories")
products = importlib.import_module("lira_beaty.admin.products")
calendar_mod = importlib.import_module("lira_beaty.admin.calendar")

_MISSING = object()


class JsonRequest:
    def __init__(self, body=_MISSING, match_info=None, query=None):
        self._body = body
        self.match_info = match_info or {}
        self.query = query or {}

    async def json(self):
        if self._body is _MISSING:
            raise ValueError("invalid json")
        return self._body


def payload(response):
    return json.loads(response.text)


class ServiceRoutesTests(unittest.TestCase):
    def test_service_and_category_routes_registered(self):
        app = create_admin_app()
        methods = {
            (route.method, route.resource.canonical)
            for route in app.router.routes()
            if route.resource is not None
        }
        for expected in (
            ("GET", "/admin/api/services"),
            ("POST", "/admin/api/services"),
            ("PUT", "/admin/api/services/{service_id}"),
            ("DELETE", "/admin/api/services/{service_id}"),
            ("GET", "/admin/api/categories"),
            ("POST", "/admin/api/categories"),
            ("PUT", "/admin/api/categories/{category_id}"),
            ("DELETE", "/admin/api/categories/{category_id}"),
        ):
            self.assertIn(expected, methods)


class ServicesTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Маникюр + покрытие', 90, 2800, 'ногти', 1)",
            "insert into services(id, name, duration, price, category, active) "
            "values (2, 'Скрытая услуга', 60, 1000, 'другое', 0)",
        )

    def test_create_service_with_defaults(self):
        response = run(
            services.service_create(
                JsonRequest({"name": "  Новая услуга  ", "category": "  уход  "})
            )
        )
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Новая услуга")
        self.assertEqual(item["category"], "уход")
        self.assertEqual(item["duration"], 60)
        self.assertEqual(item["price"], 0)
        self.assertEqual(item["active"], 1)
        self.assertEqual(self.db.scalar("select count(*) from services"), 3)

    def test_create_service_with_all_fields(self):
        response = run(
            services.service_create(
                JsonRequest(
                    {
                        "name": "Педикюр",
                        "category": "ногти",
                        "duration": 120,
                        "price": 3500,
                        "active": 0,
                    }
                )
            )
        )
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["duration"], 120)
        self.assertEqual(item["price"], 3500)
        self.assertEqual(item["active"], 0)
        row = self.db.one("select duration, price, category, active from services where id = :id", {"id": item["id"]})
        self.assertEqual(
            row,
            {"duration": 120, "price": 3500, "category": "ногти", "active": 0},
        )

    def test_create_service_validation(self):
        cases = [
            ({}, "Название"),
            ({"name": "   ", "category": "x"}, "Название"),
            ({"name": "x" * 201, "category": "x"}, "Название"),
            ({"name": "Услуга"}, "Категория"),
            ({"name": "Услуга", "category": ""}, "Категория"),
            ({"name": "Услуга", "category": "x" * 101}, "Категория"),
            ({"name": "Услуга", "category": "x", "duration": 4}, "Длительность"),
            ({"name": "Услуга", "category": "x", "duration": 1441}, "Длительность"),
            ({"name": "Услуга", "category": "x", "duration": "abc"}, "Длительность"),
            ({"name": "Услуга", "category": "x", "duration": True}, "Длительность"),
            ({"name": "Услуга", "category": "x", "price": -1}, "Цена"),
            ({"name": "Услуга", "category": "x", "price": 100000001}, "Цена"),
            ({"name": "Услуга", "category": "x", "price": "abc"}, "Цена"),
            ({"name": "Услуга", "category": "x", "price": True}, "Цена"),
            ({"name": "Услуга", "category": "x", "active": 2}, "Статус"),
            ({"name": "Услуга", "category": "x", "active": "может быть"}, "Статус"),
        ]
        for body, fragment in cases:
            with self.subTest(body=body):
                response = run(services.service_create(JsonRequest(body)))
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])
        self.assertEqual(self.db.scalar("select count(*) from services"), 2)

    def test_create_service_rejects_bad_json(self):
        for request in (
            JsonRequest(),
            JsonRequest(body=["not", "object"]),
            JsonRequest(body="string"),
        ):
            response = run(services.service_create(request))
            self.assertEqual(response.status, 400)
            self.assertIn("JSON", payload(response)["error"])

    def test_update_service_full_and_partial(self):
        response = run(
            services.service_update(
                JsonRequest(
                    {
                        "name": "Маникюр",
                        "category": "уход",
                        "duration": 75,
                        "price": 3100,
                        "active": 0,
                    },
                    match_info={"service_id": "1"},
                )
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(
            {
                "name": item["name"],
                "category": item["category"],
                "duration": item["duration"],
                "price": item["price"],
                "active": item["active"],
            },
            {
                "name": "Маникюр",
                "category": "уход",
                "duration": 75,
                "price": 3100,
                "active": 0,
            },
        )

        response = run(
            services.service_update(
                JsonRequest({"price": 2500}, match_info={"service_id": "1"})
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Маникюр")
        self.assertEqual(item["category"], "уход")
        self.assertEqual(item["duration"], 75)
        self.assertEqual(item["price"], 2500)
        self.assertEqual(item["active"], 0)

    def test_update_service_validation_does_not_change_row(self):
        cases = [
            ({"name": "   "}, "Название"),
            ({"category": ""}, "Категория"),
            ({"duration": 0}, "Длительность"),
            ({"price": -5}, "Цена"),
            ({"active": 9}, "Статус"),
        ]
        for body, fragment in cases:
            with self.subTest(body=body):
                response = run(
                    services.service_update(
                        JsonRequest(body, match_info={"service_id": "1"})
                    )
                )
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])
        row = self.db.one(
            "select name, category, duration, price, active from services where id = 1"
        )
        self.assertEqual(
            row,
            {
                "name": "Маникюр + покрытие",
                "category": "ногти",
                "duration": 90,
                "price": 2800,
                "active": 1,
            },
        )

    def test_update_missing_service_and_bad_json(self):
        response = run(
            services.service_update(
                JsonRequest({"price": 100}, match_info={"service_id": "999"})
            )
        )
        self.assertEqual(response.status, 404)

        response = run(
            services.service_update(
                JsonRequest({"price": 100}, match_info={"service_id": "abc"})
            )
        )
        self.assertEqual(response.status, 404)

        response = run(
            services.service_update(JsonRequest(match_info={"service_id": "1"}))
        )
        self.assertEqual(response.status, 400)

        response = run(
            services.service_update(
                JsonRequest(match_info={"service_id": "1"})
            )
        )
        self.assertEqual(response.status, 400)

    def test_delete_service_with_and_without_bookings(self):
        self.db.seed(
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) values "
                "(1, 10, 'Анна', 1, '2026-12-20', '10:00', 2800, null, 'paid', "
                "1000, 'ch1')"
            )
        )
        response = run(
            services.service_delete(JsonRequest(match_info={"service_id": "1"}))
        )
        self.assertEqual(response.status, 409)
        self.assertIn("записи", payload(response)["error"])
        self.assertEqual(self.db.scalar("select count(*) from services where id = 1"), 1)

        response = run(
            services.service_delete(JsonRequest(match_info={"service_id": "2"}))
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(self.db.scalar("select count(*) from services where id = 2"), 0)

        response = run(
            services.service_delete(JsonRequest(match_info={"service_id": "2"}))
        )
        self.assertEqual(response.status, 404)
        response = run(
            services.service_delete(JsonRequest(match_info={"service_id": "abc"}))
        )
        self.assertEqual(response.status, 404)

    def test_created_and_updated_service_visible_in_calendar_services_list(self):
        run(
            services.service_create(
                JsonRequest(
                    {"name": "Брови", "category": "лицо", "duration": 30, "price": 900}
                )
            )
        )
        run(
            services.service_update(
                JsonRequest({"price": 1100}, match_info={"service_id": "2"})
            )
        )
        response = run(calendar_mod.services_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        items = payload(response)["items"]
        self.assertEqual(len(items), 3)
        created = next(item for item in items if item["name"] == "Брови")
        self.assertEqual(created["category"], "лицо")
        self.assertEqual(created["duration"], 30)
        hidden = next(item for item in items if item["id"] == 2)
        self.assertEqual(hidden["price"], 1100)
        self.assertEqual(hidden["active"], 0)


class CategoriesTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)

    def _create_product(self, name, category, price=500):
        return run(
            products.product_create(
                JsonRequest({"name": name, "category": category, "price": price})
            )
        )

    def test_create_and_list_category(self):
        response = run(categories.category_create(JsonRequest({"name": "  Уход  "})))
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Уход")
        self.assertEqual(item["total"], 0)
        self.assertEqual(item["active"], 0)
        self.assertTrue(item["id"] > 0)

        response = run(categories.categories_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(data["total"], 1)
        self.assertEqual(
            [(c["name"], c["total"], c["active"]) for c in data["items"]],
            [("Уход", 0, 0)],
        )

    def test_create_category_validation_and_duplicates(self):
        response = run(categories.category_create(JsonRequest({"name": "Уход"})))
        self.assertEqual(response.status, 201)
        response = run(categories.category_create(JsonRequest({"name": " уход "})))
        self.assertEqual(response.status, 409)
        for body in ({}, {"name": "   "}, {"name": "x" * 101}, {"name": 5}):
            with self.subTest(body=body):
                response = run(categories.category_create(JsonRequest(body)))
                self.assertEqual(response.status, 400)
        response = run(categories.category_create(JsonRequest(body=["x"])))
        self.assertEqual(response.status, 400)
        response = run(categories.category_create(JsonRequest()))
        self.assertEqual(response.status, 400)

    def test_creating_product_registers_category_and_products_list_includes_it(self):
        response = self._create_product("Крем", "Уход")
        self.assertEqual(response.status, 201)
        self.assertEqual(
            self.db.rows("select name from product_categories"),
            [{"name": "Уход"}],
        )
        # Регистр не создаёт дубль категории.
        response = self._create_product("Тоник", "уход", 300)
        self.assertEqual(response.status, 201)
        self.assertEqual(self.db.scalar("select count(*) from product_categories"), 1)

        response = run(products.products_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(
            [(c["name"], c["total"], c["active"]) for c in data["categories"]],
            [("Уход", 2, 2)],
        )

    def test_updating_product_category_creates_missing_category(self):
        self._create_product("Крем", "Уход")
        response = run(
            products.product_update(
                JsonRequest({"category": "Тело"}, match_info={"product_id": "1"})
            )
        )
        self.assertEqual(response.status, 200)
        names = {row["name"] for row in self.db.rows("select name from product_categories")}
        self.assertIn("Тело", names)

    def test_categories_list_includes_legacy_product_categories(self):
        self.db.seed(
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, active) values "
            "(1, 'Крем', 'Уход', 500, null, '🧴', '', null, 1)"
        )
        response = run(categories.categories_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        items = payload(response)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "Уход")
        self.assertIsNone(items[0]["id"])
        self.assertEqual(items[0]["total"], 1)

    def test_rename_category_updates_products(self):
        self._create_product("Крем", "Уход")
        self._create_product("Тоник", "уход")
        category_id = self.db.scalar("select id from product_categories where name = 'Уход'")
        response = run(
            categories.category_update(
                JsonRequest({"name": "Тело"}, match_info={"category_id": str(category_id)})
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Тело")
        self.assertEqual(item["total"], 2)
        self.assertEqual(
            {row["category"] for row in self.db.rows("select category from products")},
            {"Тело"},
        )
        self.assertEqual(
            self.db.rows("select name from product_categories"),
            [{"name": "Тело"}],
        )

    def test_rename_category_validation_and_duplicates(self):
        self._create_product("Крем", "Уход")
        self._create_product("Шампунь", "Волосы")
        category_id = self.db.scalar("select id from product_categories where name = 'Уход'")
        other_id = self.db.scalar("select id from product_categories where name = 'Волосы'")
        response = run(
            categories.category_update(
                JsonRequest({"name": " волосы "}, match_info={"category_id": str(category_id)})
            )
        )
        self.assertEqual(response.status, 409)
        response = run(
            categories.category_update(
                JsonRequest({"name": "Уход"}, match_info={"category_id": str(category_id)})
            )
        )
        self.assertEqual(response.status, 200)
        response = run(
            categories.category_update(
                JsonRequest({"name": ""}, match_info={"category_id": str(category_id)})
            )
        )
        self.assertEqual(response.status, 400)
        response = run(
            categories.category_update(
                JsonRequest({"name": "x"}, match_info={"category_id": "999"})
            )
        )
        self.assertEqual(response.status, 404)
        response = run(
            categories.category_update(
                JsonRequest({"name": "x"}, match_info={"category_id": "abc"})
            )
        )
        self.assertEqual(response.status, 404)
        response = run(categories.category_update(JsonRequest(match_info={"category_id": str(other_id)})))
        self.assertEqual(response.status, 400)
        self.assertEqual(
            {row["category"] for row in self.db.rows("select category from products")},
            {"Уход", "Волосы"},
        )

    def test_delete_category_only_when_empty(self):
        self._create_product("Крем", "Уход")
        run(categories.category_create(JsonRequest({"name": "Пустая"})))
        used_id = self.db.scalar("select id from product_categories where name = 'Уход'")
        empty_id = self.db.scalar("select id from product_categories where name = 'Пустая'")

        response = run(
            categories.category_delete(JsonRequest(match_info={"category_id": str(used_id)}))
        )
        self.assertEqual(response.status, 409)
        self.assertEqual(self.db.scalar("select count(*) from product_categories"), 2)

        response = run(
            categories.category_delete(JsonRequest(match_info={"category_id": str(empty_id)}))
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(
            self.db.rows("select name from product_categories"),
            [{"name": "Уход"}],
        )

        response = run(
            categories.category_delete(JsonRequest(match_info={"category_id": str(empty_id)}))
        )
        self.assertEqual(response.status, 404)
        response = run(
            categories.category_delete(JsonRequest(match_info={"category_id": "abc"}))
        )
        self.assertEqual(response.status, 404)


if __name__ == "__main__":
    unittest.main()
