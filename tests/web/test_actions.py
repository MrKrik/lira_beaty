import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from lira_beaty.web.routes.checkout import api_test_booking
from lira_beaty.web.routes.orders import api_test_purchase
from lira_beaty.web.routes.profile import api_profile

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run


class JsonRequest:
    def __init__(self, body):
        self.body = body

    async def json(self):
        return self.body


class TestActionsTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)

    def test_test_purchase_persists_server_priced_items(self):
        self.db.seed(
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, active) values "
            "(1, 'Крем', 'Уход', 890, null, '🧴', '', null, 1)"
        )
        request = JsonRequest(
            {
                "initData": "verified",
                "items": [{"product_id": 1, "quantity": 2, "price": 1}],
            }
        )

        with patch(
            "lira_beaty.web.routes.orders.verify_init_data",
            return_value={"id": 42},
        ):
            response = run(api_test_purchase(request))

        body = json.loads(response.text)
        order = self.db.one("select * from product_orders")
        item = self.db.one("select * from product_order_items")
        self.assertEqual(response.status, 200)
        self.assertEqual(body["total"], 1780)
        self.assertEqual(order["status"], "test")
        self.assertEqual(order["user_id"], 42)
        self.assertEqual(order["total"], 1780)
        self.assertEqual(item["price"], 890)
        self.assertEqual(item["quantity"], 2)

    def test_test_booking_persists_without_payment(self):
        self.db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (7, 'Маникюр', 90, 2800, 'ногти', 1)"
        )
        request = JsonRequest(
            {
                "initData": "verified",
                "service_id": 7,
                "date": "2030-01-02",
                "time": "10:00",
            }
        )

        with (
            patch(
                "lira_beaty.web.routes.checkout.verify_init_data",
                return_value={"id": 42, "first_name": "Аня"},
            ),
            patch(
                "lira_beaty.web.routes.checkout.free_slots",
                AsyncMock(return_value=["10:00"]),
            ),
        ):
            response = run(api_test_booking(request))

        body = json.loads(response.text)
        booking = self.db.one("select * from bookings")
        self.assertEqual(response.status, 200)
        self.assertEqual(body["status"], "test")
        self.assertEqual(booking["status"], "test")
        self.assertEqual(booking["price"], 2800)
        self.assertEqual(booking["user_id"], 42)
        self.assertEqual(booking["user_name"], "Аня")

    def test_profile_includes_test_product_orders(self):
        self.db.seed(
            "insert into product_orders(id, user_id, status, total, created) "
            "values (3, 42, 'test', 1780, 1000)",
            "insert into product_order_items(id, order_id, product_id, name, "
            "price, quantity) values (1, 3, 1, 'Крем', 890, 2)",
        )
        request = type(
            "ProfileRequest",
            (),
            {"query": {"initData": "verified"}},
        )()

        with patch(
            "lira_beaty.web.routes.profile.verify_init_data",
            return_value={"id": 42},
        ):
            response = run(api_profile(request))

        body = json.loads(response.text)
        self.assertEqual(response.status, 200)
        self.assertEqual(body["orders"][0]["id"], 3)
        self.assertEqual(body["orders"][0]["items"][0]["quantity"], 2)
        self.assertTrue(body["registered"])
        self.assertTrue(body["created_now"])
        user = self.db.one("select * from users where id=42")
        self.assertIsNotNone(user)
        self.assertEqual(user["id"], 42)

        # Повторный вход обновляет карточку, а не падает на дубликате id.
        with patch(
            "lira_beaty.web.routes.profile.verify_init_data",
            return_value={"id": 42, "first_name": "Аня"},
        ):
            again = run(api_profile(request))
        again_body = json.loads(again.text)
        self.assertEqual(again.status, 200)
        self.assertFalse(again_body["created_now"])
        self.assertEqual(again_body["user"]["first_name"], "Аня")
        self.assertEqual(self.db.scalar("select count(*) from users"), 1)


if __name__ == "__main__":
    unittest.main()
