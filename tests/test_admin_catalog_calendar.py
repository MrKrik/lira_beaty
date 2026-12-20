import asyncio
import importlib
import json
import sqlite3
import time
import unittest
from datetime import date
from unittest.mock import patch

from lira_beaty.admin import create_admin_app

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


def products_database():
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.executescript(
        """
        create table products(
            id integer primary key,
            name text not null,
            category text not null,
            price int not null,
            old_price int,
            emoji text not null,
            description text not null,
            sale text,
            active int not null default 1
        );
        insert into products values(
            1, 'Крем для рук «Шёлк»', 'Уход', 890, 1090, '🧴',
            'Питание и мягкость', 'Хит', 1
        );
        insert into products values(
            2, 'Шампунь Balance', 'Волосы', 1290, null, '🫧',
            'Деликатное очищение', null, 1
        );
        insert into products values(
            3, 'Скрытый товар', 'Аксессуары', 100, null, '📦',
            '', null, 0
        );
        """
    )
    return database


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
        self.database = products_database()
        self.patcher = patch.object(products, "db", self.database)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.database.close()

    def test_list_returns_all_products_with_active_first(self):
        response = asyncio.run(products.products_list(JsonRequest()))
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
        response = asyncio.run(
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

        row = self.database.execute(
            "select * from products where id=1"
        ).fetchone()
        self.assertEqual(row["name"], "Крем для тела")
        self.assertEqual(row["active"], 0)

    def test_partial_update_keeps_other_fields(self):
        response = asyncio.run(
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
        response = asyncio.run(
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
                response = asyncio.run(
                    products.product_update(
                        JsonRequest(body, match_info={"product_id": "1"})
                    )
                )
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])

        row = self.database.execute(
            "select name, price, active from products where id=1"
        ).fetchone()
        self.assertEqual(row["name"], "Крем для рук «Шёлк»")
        self.assertEqual(row["price"], 890)
        self.assertEqual(row["active"], 1)

    def test_update_missing_product_and_bad_json(self):
        response = asyncio.run(
            products.product_update(
                JsonRequest({"price": 10}, match_info={"product_id": "999"})
            )
        )
        self.assertEqual(response.status, 404)

        response = asyncio.run(
            products.product_update(JsonRequest(match_info={"product_id": "1"}))
        )
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

        response = asyncio.run(
            products.product_create(JsonRequest(body=["not", "object"]))
        )
        self.assertEqual(response.status, 400)

    def test_create_product_with_defaults(self):
        response = asyncio.run(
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
        self.assertEqual(
            self.database.execute("select count(*) from products").fetchone()[0], 4
        )

    def test_create_product_requires_name_category_price(self):
        for body in (
            {"category": "Уход", "price": 500},
            {"name": "Товар", "price": 500},
            {"name": "Товар", "category": "Уход"},
            {"name": "Товар", "category": "Уход", "price": "abc"},
        ):
            with self.subTest(body=body):
                response = asyncio.run(products.product_create(JsonRequest(body)))
                self.assertEqual(response.status, 400)


def calendar_database():
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.executescript(
        """
        create table services(
            id integer primary key, name text, duration int, price int,
            category text, active int
        );
        create table users(
            id integer primary key, first_name text, last_name text,
            username text, photo_url text, created real, updated real
        );
        create table bookings(
            id integer primary key autoincrement, user_id int, user_name text,
            service_id int, day text, time text, price int, promo text,
            status text, created real, charge_id text
        );
        insert into services values(
            1, 'Маникюр + покрытие', 90, 2800, 'ногти', 1
        );
        insert into services values(2, 'Стрижка', 60, 2500, 'волосы', 1);
        insert into services values(3, 'Скрытая услуга', 60, 1000, 'другое', 0);
        insert into services values(4, 'Длинная услуга', 150, 5000, 'волосы', 1);
        insert into users values(10, 'Анна', '', 'anna', '', 1, 1);
        """
    )
    now = time.time()
    rows = [
        # id 1: оплачено 10:00–11:30, 20 декабря
        (1, 10, "Анна", 1, "2026-12-20", "10:00", 2800, None, "paid", 1000.0, "ch1"),
        # id 2: активная бронь (ожидает оплаты) 13:00–14:00, 20 декабря
        (2, 11, "Иван", 2, "2026-12-20", "13:00", 2500, None, "pending", now - 60, None),
        # id 3: отменённая запись, 21 декабря
        (3, 12, "Пётр", 2, "2026-12-21", "12:00", 2500, None, "cancelled", 1000.0, None),
        # id 4: тестовая запись, 21 декабря
        (4, 13, "Тест", 2, "2026-12-21", "15:00", 2500, None, "test", 1000.0, None),
        # id 5: просроченная бронь (ожидает оплаты), 22 декабря
        (5, 14, "Старая бронь", 2, "2026-12-22", "11:00", 2500, None, "pending", 1000.0, None),
        # id 6: запись в следующем месяце
        (6, 15, "Январь", 2, "2027-01-05", "10:00", 2500, None, "paid", 1000.0, None),
        # id 7: запись на скрытую услугу
        (7, 16, "Скрытая", 3, "2026-12-24", "10:00", 1000, None, "cancelled", 1000.0, None),
    ]
    database.executemany(
        "insert into bookings(id,user_id,user_name,service_id,day,time,price,promo,status,created,charge_id) "
        "values(?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    return database


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.database = calendar_database()
        self.patchers = [
            patch.object(calendar_mod, "db", self.database),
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
        self.database.close()

    def booking(self, booking_id):
        return self.database.execute(
            "select * from bookings where id=?", (booking_id,)
        ).fetchone()

    def update(self, booking_id, body):
        return asyncio.run(
            calendar_mod.booking_update(
                JsonRequest(body, match_info={"booking_id": str(booking_id)})
            )
        )

    def create(self, body):
        return asyncio.run(calendar_mod.booking_create(JsonRequest(body)))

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

        response = asyncio.run(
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
        count_before = self.database.execute(
            "select count(*) from bookings"
        ).fetchone()[0]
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
            self.database.execute("select count(*) from bookings").fetchone()[0],
            count_before,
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
        count_before = self.database.execute(
            "select count(*) from bookings"
        ).fetchone()[0]
        for body, fragment in cases:
            with self.subTest(body=body):
                response = self.create(body)
                self.assertEqual(response.status, 400)
                self.assertIn(fragment, payload(response)["error"])
        self.assertEqual(
            self.database.execute("select count(*) from bookings").fetchone()[0],
            count_before,
        )

        response = asyncio.run(calendar_mod.booking_create(JsonRequest()))
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

    def test_calendar_returns_only_month_items(self):
        response = asyncio.run(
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
        response = asyncio.run(calendar_mod.calendar_list(JsonRequest()))
        self.assertEqual(response.status, 200)
        data = payload(response)
        today = date.today()
        self.assertEqual(data["month"], f"{today:%Y-%m}")

        for month in ("2026-13", "2026-00", "12-2026", "abc", "1999-01"):
            with self.subTest(month=month):
                response = asyncio.run(
                    calendar_mod.calendar_list(JsonRequest(query={"month": month}))
                )
                self.assertEqual(response.status, 400)

    def test_services_list_includes_inactive(self):
        response = asyncio.run(calendar_mod.services_list(JsonRequest()))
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

        response = asyncio.run(
            calendar_mod.booking_update(
                JsonRequest(match_info={"booking_id": "2"})
            )
        )
        self.assertEqual(response.status, 400)
        self.assertIn("JSON", payload(response)["error"])

        response = asyncio.run(
            calendar_mod.booking_update(
                JsonRequest(["bad"], match_info={"booking_id": "2"})
            )
        )
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
