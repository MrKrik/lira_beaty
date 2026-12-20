import asyncio
import importlib
import json
import time
import unittest
from datetime import date
from unittest.mock import patch

from lira_beaty.admin import create_admin_app

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run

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


class AdminRoutesTests(unittest.TestCase):
    def test_catalog_and_calendar_routes_registered(self):
        app = create_admin_app()
        paths = {
            route.resource.canonical
            for route in app.router.routes()
            if route.resource is not None
        }
        self.assertIn("/admin/api/products", paths)
        self.assertIn("/admin/api/products/{product_id}", paths)
        self.assertIn("/admin/api/calendar", paths)
        self.assertIn("/admin/api/services", paths)
        methods = {
            (route.method, route.resource.canonical)
            for route in app.router.routes()
            if route.resource is not None
        }
        self.assertIn(("POST", "/admin/api/orders"), methods)
        self.assertIn(("PUT", "/admin/api/orders/{booking_id}"), methods)


class ProductsTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        self.db.seed(
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, active) values "
            "(1, 'Крем для рук «Шёлк»', 'Уход', 890, 1090, '🧴', "
            "'Питание и мягкость', 'Хит', 1)",
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, active) values "
            "(2, 'Шампунь Balance', 'Волосы', 1290, null, '🫧', "
            "'Деликатное очищение', null, 1)",
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, active) values "
            "(3, 'Скрытый товар', 'Аксессуары', 100, null, '📦', '', null, 0)",
        )

    def test_list_returns_all_products_with_active_first(self):
        response = run(products.products_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["active"], 2)
        self.assertEqual([item["id"] for item in data["items"]], [2, 1, 3])
        self.assertEqual(data["items"][1]["sale"], "Хит")

    def test_update_product_changes_all_fields(self):
        body = {
            "name": "Крем для тела",
            "category": "тело",
            "price": 950,
            "old_price": 1200,
            "emoji": "🧴",
            "description": "Новое описание",
            "sale": "−10%",
            "active": 0,
        }
        response = run(
            products.product_update(
                JsonRequest(body, match_info={"product_id": "1"})
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Крем для тела")
        self.assertEqual(item["category"], "тело")
        self.assertEqual(item["price"], 950)
        self.assertEqual(item["old_price"], 1200)
        self.assertEqual(item["description"], "Новое описание")
        self.assertEqual(item["sale"], "−10%")
        self.assertEqual(item["active"], 0)

        row = self.db.one("select * from products where id=1")
        self.assertEqual(row["name"], "Крем для тела")
        self.assertEqual(row["active"], 0)

    def test_partial_update_keeps_other_fields(self):
        response = run(
            products.product_update(
                JsonRequest({"price": 1000}, match_info={"product_id": "2"})
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Шампунь Balance")
        self.assertEqual(item["price"], 1000)
        self.assertEqual(item["old_price"], None)

    def test_clearing_old_price_and_sale(self):
        response = run(
            products.product_update(
                JsonRequest(
                    {"old_price": None, "sale": ""},
                    match_info={"product_id": "1"},
                )
            )
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertIsNone(item["old_price"])
        self.assertIsNone(item["sale"])

    def test_update_rejects_invalid_values(self):
        cases = [
            ({"price": -1}, "Цена"),
            ({"price": "abc"}, "Цена"),
            ({"price": None}, "Цена"),
            ({"price": True}, "Цена"),
            ({"name": "   "}, "Название"),
            ({"category": ""}, "Категория"),
            ({"active": 5}, "Статус"),
            ({"name": "x" * 201}, "Название"),
        ]
        for body, fragment in cases:
            with self.subTest(body=body):
                response = run(
                    products.product_update(
                        JsonRequest(body, match_info={"product_id": "1"})
                    )
                )
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])

        row = self.db.one("select name, price, active from products where id=1")
        self.assertEqual(row["name"], "Крем для рук «Шёлк»")
        self.assertEqual(row["price"], 890)
        self.assertEqual(row["active"], 1)

    def test_update_missing_product_and_bad_json(self):
        response = run(
            products.product_update(
                JsonRequest({"price": 10}, match_info={"product_id": "999"})
            )
        )
        self.assertEqual(response.status, 404)

        response = run(
            products.product_update(JsonRequest(match_info={"product_id": "1"}))
        )
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

        response = run(
            products.product_create(JsonRequest(body=["not", "object"]))
        )
        self.assertEqual(response.status, 400)

    def test_create_product_with_defaults(self):
        response = run(
            products.product_create(
                JsonRequest({"name": "Новый товар", "category": "Уход", "price": 500})
            )
        )
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["name"], "Новый товар")
        self.assertEqual(item["price"], 500)
        self.assertEqual(item["emoji"], "🛍️")
        self.assertEqual(item["description"], "")
        self.assertIsNone(item["old_price"])
        self.assertIsNone(item["sale"])
        self.assertEqual(item["active"], 1)
        self.assertEqual(self.db.scalar("select count(*) from products"), 4)

    def test_create_product_requires_name_category_price(self):
        for body in (
            {"category": "Уход", "price": 500},
            {"name": "Товар", "price": 500},
            {"name": "Товар", "category": "Уход"},
            {"name": "Товар", "category": "Уход", "price": "abc"},
        ):
            with self.subTest(body=body):
                response = run(products.product_create(JsonRequest(body)))
                self.assertEqual(response.status, 400)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        now = time.time()
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Маникюр + покрытие', 90, 2800, 'ногти', 1)",
            "insert into services(id, name, duration, price, category, active) "
            "values (2, 'Стрижка', 60, 2500, 'волосы', 1)",
            "insert into services(id, name, duration, price, category, active) "
            "values (3, 'Скрытая услуга', 60, 1000, 'другое', 0)",
            "insert into services(id, name, duration, price, category, active) "
            "values (4, 'Длинная услуга', 150, 5000, 'волосы', 1)",
            "insert into users(id, first_name, last_name, username, photo_url, "
            "created, updated) values (10, 'Анна', '', 'anna', '', 1, 1)",
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 1,
                    "user_id": 10,
                    "user_name": "Анна",
                    "service_id": 1,
                    "day": "2026-12-20",
                    "time": "10:00",
                    "price": 2800,
                    "promo": None,
                    "status": "paid",
                    "created": 1000.0,
                    "charge_id": "ch1",
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 2,
                    "user_id": 11,
                    "user_name": "Иван",
                    "service_id": 2,
                    "day": "2026-12-20",
                    "time": "13:00",
                    "price": 2500,
                    "promo": None,
                    "status": "pending",
                    "created": now - 60,
                    "charge_id": None,
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 3,
                    "user_id": 12,
                    "user_name": "Пётр",
                    "service_id": 2,
                    "day": "2026-12-21",
                    "time": "12:00",
                    "price": 2500,
                    "promo": None,
                    "status": "cancelled",
                    "created": 1000.0,
                    "charge_id": None,
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 4,
                    "user_id": 13,
                    "user_name": "Тест",
                    "service_id": 2,
                    "day": "2026-12-21",
                    "time": "15:00",
                    "price": 2500,
                    "promo": None,
                    "status": "test",
                    "created": 1000.0,
                    "charge_id": None,
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 5,
                    "user_id": 14,
                    "user_name": "Старая бронь",
                    "service_id": 2,
                    "day": "2026-12-22",
                    "time": "11:00",
                    "price": 2500,
                    "promo": None,
                    "status": "pending",
                    "created": 1000.0,
                    "charge_id": None,
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 6,
                    "user_id": 15,
                    "user_name": "Январь",
                    "service_id": 2,
                    "day": "2027-01-05",
                    "time": "10:00",
                    "price": 2500,
                    "promo": None,
                    "status": "paid",
                    "created": 1000.0,
                    "charge_id": None,
                },
            ),
            (
                "insert into bookings(id, user_id, user_name, service_id, day, "
                "time, price, promo, status, created, charge_id) "
                "values (:id, :user_id, :user_name, :service_id, :day, :time, "
                ":price, :promo, :status, :created, :charge_id)",
                {
                    "id": 7,
                    "user_id": 16,
                    "user_name": "Скрытая",
                    "service_id": 3,
                    "day": "2026-12-24",
                    "time": "10:00",
                    "price": 1000,
                    "promo": None,
                    "status": "cancelled",
                    "created": 1000.0,
                    "charge_id": None,
                },
            ),
        )
        self.patchers = [
            patch.object(calendar_mod, "OPEN_HOUR", 10),
            patch.object(calendar_mod, "CLOSE_HOUR", 20),
            patch.object(calendar_mod, "HOLD_SECONDS", 900),
            patch.object(calendar_mod, "SYMBOL", "₽"),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self):
        for patcher in self.patchers:
            patcher.stop()

    def booking(self, booking_id):
        return self.db.one(
            "select * from bookings where id=:id", {"id": booking_id}
        )

    def update(self, booking_id, body):
        return run(
            calendar_mod.booking_update(
                JsonRequest(body, match_info={"booking_id": str(booking_id)})
            )
        )

    def create(self, body):
        return run(calendar_mod.booking_create(JsonRequest(body)))

    def test_concurrent_booking_requests_only_one_succeeds(self):
        body = {
            "service_id": 2,
            "day": "2026-12-23",
            "time": "10:00",
            "status": "paid",
        }

        async def book_both():
            return await asyncio.gather(
                calendar_mod.booking_create(JsonRequest(dict(body))),
                calendar_mod.booking_create(JsonRequest(dict(body))),
            )

        responses = run(book_both())
        statuses = sorted(response.status for response in responses)
        self.assertEqual(statuses, [201, 409])
        conflict = next(r for r in responses if r.status == 409)
        self.assertIn("пересекается", payload(conflict)["error"])
        self.assertEqual(
            self.db.scalar(
                "select count(*) from bookings where day=:day and time=:time "
                "and status='paid'",
                {"day": "2026-12-23", "time": "10:00"},
            ),
            1,
        )

    def test_create_booking_with_service_price_by_default(self):
        before = time.time()
        response = self.create(
            {
                "service_id": 2,
                "day": "2026-12-23",
                "time": "10:00",
                "user_name": "  Новый клиент  ",
            }
        )
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["service_id"], 2)
        self.assertEqual(item["service_name"], "Стрижка")
        self.assertEqual(item["day"], "2026-12-23")
        self.assertEqual(item["time"], "10:00")
        self.assertEqual(item["price"], 2500)
        self.assertEqual(item["status"], "paid")
        self.assertEqual(item["user_name"], "Новый клиент")
        self.assertIsNone(item["user_id"])
        self.assertFalse(item["hold_active"])
        self.assertGreaterEqual(item["created"], before)
        self.assertEqual(self.booking(item["id"])["promo"], None)

        response = run(
            calendar_mod.calendar_list(JsonRequest(query={"month": "2026-12"}))
        )
        ids = [entry["id"] for entry in payload(response)["items"]]
        self.assertIn(item["id"], ids)

    def test_create_booking_with_custom_price_and_pending_hold(self):
        response = self.create(
            {
                "service_id": 2,
                "day": "2026-12-23",
                "time": "12:00",
                "price": 2000,
                "status": "pending",
            }
        )
        self.assertEqual(response.status, 201)
        item = payload(response)["item"]
        self.assertEqual(item["price"], 2000)
        self.assertEqual(item["status"], "pending")
        self.assertTrue(item["hold_active"])
        self.assertEqual(item["user_name"], "")

        # Новая активная бронь занимает слот.
        response = self.create(
            {
                "service_id": 2,
                "day": "2026-12-23",
                "time": "12:30",
                "status": "paid",
            }
        )
        self.assertEqual(response.status, 409)
        self.assertIn(f"#{item['id']}", payload(response)["error"])

    def test_create_booking_conflict_and_adjacent_slot(self):
        count_before = self.db.scalar("select count(*) from bookings")
        # 11:00–12:30 пересекается с оплаченной записью #1 (10:00–11:30).
        response = self.create(
            {
                "service_id": 1,
                "day": "2026-12-20",
                "time": "11:00",
                "status": "paid",
            }
        )
        self.assertEqual(response.status, 409)
        error = payload(response)["error"]
        self.assertIn("пересекается", error)
        self.assertIn("#1", error)
        self.assertEqual(
            self.db.scalar("select count(*) from bookings"), count_before
        )

        # 11:30–12:30 начинается ровно в конце записи #1.
        response = self.create(
            {
                "service_id": 2,
                "day": "2026-12-20",
                "time": "11:30",
                "status": "paid",
            }
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(payload(response)["item"]["time"], "11:30")

    def test_create_booking_cancelled_and_test_do_not_occupy_slot(self):
        for status in ("cancelled", "test"):
            with self.subTest(status=status):
                response = self.create(
                    {
                        "service_id": 1,
                        "day": "2026-12-20",
                        "time": "10:00",
                        "status": status,
                    }
                )
                self.assertEqual(response.status, 201)
                self.assertEqual(payload(response)["item"]["status"], status)

    def test_create_booking_validation(self):
        base = {
            "service_id": 2,
            "day": "2026-12-23",
            "time": "10:00",
        }
        cases = [
            ({**base, "service_id": None}, "Услуга"),
            ({**base, "service_id": 999}, "Услуга не найдена"),
            ({**base, "service_id": 3}, "скрыта"),
            ({"day": "2026-12-23", "time": "10:00"}, "Услуга"),
            ({"service_id": 2, "time": "10:00"}, "Дата"),
            ({"service_id": 2, "day": "2026-12-23"}, "Время"),
            ({**base, "day": "23.12.2026"}, "Дата"),
            ({**base, "time": "09:00"}, "раньше открытия"),
            ({**base, "service_id": 4, "time": "18:00"}, "не помещается"),
            ({**base, "price": -1}, "Стоимость"),
            ({**base, "price": "abc"}, "Стоимость"),
            ({**base, "status": "unknown"}, "статус"),
            ({**base, "user_name": "x" * 201}, "Клиент"),
        ]
        count_before = self.db.scalar("select count(*) from bookings")
        for body, fragment in cases:
            with self.subTest(body=body):
                response = self.create(body)
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])
        self.assertEqual(
            self.db.scalar("select count(*) from bookings"), count_before
        )

        response = run(calendar_mod.booking_create(JsonRequest()))
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

    def test_calendar_returns_only_month_items(self):
        response = run(
            calendar_mod.calendar_list(JsonRequest(query={"month": "2026-12"}))
        )
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(data["month"], "2026-12")
        self.assertEqual([item["id"] for item in data["items"]], [1, 2, 3, 4, 5, 7])
        by_id = {item["id"]: item for item in data["items"]}
        self.assertEqual(by_id[1]["service_name"], "Маникюр + покрытие")
        self.assertEqual(by_id[1]["duration"], 90)
        self.assertEqual(by_id[1]["username"], "anna")
        self.assertTrue(by_id[2]["hold_active"])
        self.assertFalse(by_id[5]["hold_active"])
        self.assertEqual(data["meta"]["open_hour"], 10)
        self.assertEqual(data["meta"]["close_hour"], 20)
        self.assertEqual(data["meta"]["symbol"], "₽")

    def test_calendar_default_month_and_invalid_month(self):
        response = run(calendar_mod.calendar_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        data = payload(response)
        today = date.today()
        self.assertEqual(data["month"], f"{today:%Y-%m}")

        for month in ("2026-13", "2026-00", "12-2026", "abc", "1999-01"):
            with self.subTest(month=month):
                response = run(
                    calendar_mod.calendar_list(JsonRequest(query={"month": month}))
                )
                self.assertEqual(response.status, 400)

    def test_services_list_includes_inactive(self):
        response = run(calendar_mod.services_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        items = payload(response)["items"]
        self.assertEqual(len(items), 4)
        self.assertEqual(items[-1]["id"], 3)
        self.assertEqual(items[-1]["active"], 0)

    def test_update_moves_booking_and_changes_fields(self):
        before = time.time()
        response = self.update(
            2,
            {
                "service_id": 1,
                "day": "2026-12-20",
                "time": "14:00",
                "user_name": "  Иван П.  ",
                "price": 3000,
                "status": "pending",
            },
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["service_id"], 1)
        self.assertEqual(item["service_name"], "Маникюр + покрытие")
        self.assertEqual(item["time"], "14:00")
        self.assertEqual(item["user_name"], "Иван П.")
        self.assertEqual(item["price"], 3000)
        self.assertEqual(item["status"], "pending")
        self.assertTrue(item["hold_active"])
        self.assertGreaterEqual(item["created"], before)
        self.assertEqual(self.booking(2)["day"], "2026-12-20")

    def test_update_rejects_overlap_with_paid_booking(self):
        response = self.update(
            2,
            {
                "service_id": 2,
                "day": "2026-12-20",
                "time": "10:30",
                "price": 2500,
                "status": "paid",
            },
        )
        self.assertEqual(response.status, 409)
        error = payload(response)["error"]
        self.assertIn("пересекается", error)
        self.assertIn("#1", error)
        row = self.booking(2)
        self.assertEqual(row["time"], "13:00")
        self.assertEqual(row["day"], "2026-12-20")
        self.assertEqual(row["status"], "pending")

        # 11:30 — сразу после оплаченной записи 10:00–11:30, пересечения нет.
        response = self.update(
            2,
            {
                "service_id": 2,
                "day": "2026-12-20",
                "time": "11:30",
                "price": 2500,
                "status": "paid",
            },
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(payload(response)["item"]["time"], "11:30")

    def test_cancelled_and_expired_bookings_do_not_block(self):
        # Отменённая запись #3 (21.12, 12:00) не мешает.
        response = self.update(
            4,
            {"day": "2026-12-21", "time": "12:00", "status": "paid"},
        )
        self.assertEqual(response.status, 200)

        # Просроченная бронь #5 (22.12, 11:00) не мешает.
        response = self.update(
            4,
            {"day": "2026-12-22", "time": "11:00", "status": "paid"},
        )
        self.assertEqual(response.status, 200)

        # Активная бронь #2 (20.12, 13:00–14:00) мешает оплаченной записи.
        response = self.update(
            4,
            {"day": "2026-12-20", "time": "13:30", "status": "paid"},
        )
        self.assertEqual(response.status, 409)
        self.assertIn("#2", payload(response)["error"])

        # Тестовая запись не занимает слот.
        response = self.update(
            4,
            {"day": "2026-12-20", "time": "13:30", "status": "test"},
        )
        self.assertEqual(response.status, 200)

    def test_pending_status_renews_hold_and_blocks_others(self):
        response = self.update(
            3,
            {"day": "2026-12-22", "time": "11:00", "status": "pending"},
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertTrue(item["hold_active"])
        self.assertGreater(item["created"], time.time() - 600)

        # Теперь новая бронь #3 занимает 11:00–12:00 и конфликтует с #4.
        response = self.update(
            4,
            {"service_id": 2, "day": "2026-12-22", "time": "11:30", "status": "paid"},
        )
        self.assertEqual(response.status, 409)
        self.assertIn("#3", payload(response)["error"])

    def test_working_hours_are_enforced(self):
        # Раньше открытия (10:00).
        response = self.update(4, {"day": "2026-12-23", "time": "09:00"})
        self.assertEqual(response.status, 400)
        self.assertIn("раньше открытия", payload(response)["error"])

        # Длинная услуга 150 минут в 18:00 заканчивается в 20:30 при закрытии 20:00.
        response = self.update(
            4,
            {
                "service_id": 4,
                "day": "2026-12-23",
                "time": "18:00",
                "price": 5000,
                "status": "paid",
            },
        )
        self.assertEqual(response.status, 400)
        self.assertIn("не помещается", payload(response)["error"])

        # В 17:00 та же услуга заканчивается в 19:30 — можно.
        response = self.update(
            4,
            {
                "service_id": 4,
                "day": "2026-12-23",
                "time": "17:00",
                "price": 5000,
                "status": "paid",
            },
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(payload(response)["item"]["time"], "17:00")

    def test_invalid_booking_fields_are_rejected(self):
        cases = [
            ({"day": "20.12.2026"}, "Дата"),
            ({"day": "2026-02-30"}, "Дата"),
            ({"time": "25:00"}, "Время"),
            ({"time": "abc"}, "Время"),
            ({"time": "10:70"}, "Время"),
            ({"time": 1000}, "Время"),
            ({"price": -1}, "Стоимость"),
            ({"price": "abc"}, "Стоимость"),
            ({"price": True}, "Стоимость"),
            ({"status": "unknown"}, "статус"),
            ({"service_id": 999}, "Услуга не найдена"),
            ({"service_id": 3}, "скрыта"),
            ({"user_name": "x" * 201}, "Клиент"),
            ({"user_name": 123}, "Клиент"),
        ]
        for body, fragment in cases:
            with self.subTest(body=body):
                response = self.update(2, body)
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])
        row = self.booking(2)
        self.assertEqual(row["day"], "2026-12-20")
        self.assertEqual(row["time"], "13:00")
        self.assertEqual(row["price"], 2500)

    def test_unchanged_inactive_service_is_allowed(self):
        response = self.update(
            7,
            {"service_id": 3, "user_name": "Скрытая клиентка", "price": 1200},
        )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertEqual(item["service_id"], 3)
        self.assertEqual(item["user_name"], "Скрытая клиентка")
        self.assertEqual(item["price"], 1200)

    def test_missing_booking_and_bad_json(self):
        response = self.update(999, {"price": 100})
        self.assertEqual(response.status, 404)

        response = run(
            calendar_mod.booking_update(
                JsonRequest(match_info={"booking_id": "2"})
            )
        )
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

        response = run(
            calendar_mod.booking_update(
                JsonRequest(["bad"], match_info={"booking_id": "2"})
            )
        )
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
