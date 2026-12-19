import asyncio
import json
import sqlite3
import unittest
from unittest.mock import patch

from lira_beaty.web.routes.checkout import api_test_booking
from lira_beaty.web.routes.orders import api_test_purchase
from lira_beaty.web.routes.profile import api_profile


class JsonRequest:
    def __init__(self, body):
        self.body = body

    async def json(self):
        return self.body


def memory_database():
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    return database


class TestActionsTests(unittest.TestCase):
    def test_test_purchase_persists_server_priced_items(self):
        database = memory_database()
        database.executescript(
            """
            create table products(id integer primary key, name text, price int, active int);
            create table product_orders(
                id integer primary key autoincrement, user_id int, status text,
                total int, created real
            );
            create table product_order_items(
                id integer primary key autoincrement, order_id int, product_id int,
                name text, price int, quantity int
            );
            insert into products values(1, 'Крем', 890, 1);
            """
        )
        request = JsonRequest(
            {
                "initData": "verified",
                "items": [{"product_id": 1, "quantity": 2, "price": 1}],
            }
        )

        with (
            patch("lira_beaty.web.routes.orders.db", database),
            patch("lira_beaty.web.routes.orders.verify_init_data", return_value={"id": 42}),
        ):
            response = asyncio.run(api_test_purchase(request))

        body = json.loads(response.text)
        order = database.execute("select * from product_orders").fetchone()
        item = database.execute("select * from product_order_items").fetchone()
        self.assertEqual(response.status, 200)
        self.assertEqual(body["total"], 1780)
        self.assertEqual(order["status"], "test")
        self.assertEqual(item["price"], 890)
        self.assertEqual(item["quantity"], 2)

    def test_test_booking_persists_without_payment(self):
        database = memory_database()
        database.executescript(
            """
            create table services(
                id integer primary key, name text, duration int, price int,
                category text not null default 'другое', active int not null default 1
            );
            create table bookings(
                id integer primary key autoincrement, user_id int, user_name text,
                service_id int, day text, time text, price int, promo text,
                status text, created real, charge_id text
            );
            insert into services(id,name,duration,price,category,active)
                values(7, 'Маникюр', 90, 2800, 'ногти', 1);
            """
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
            patch("lira_beaty.web.routes.checkout.db", database),
            patch("lira_beaty.web.routes.checkout.verify_init_data", return_value={"id": 42, "first_name": "Аня"}),
            patch("lira_beaty.web.routes.checkout.free_slots", return_value=["10:00"]),
        ):
            response = asyncio.run(api_test_booking(request))

        body = json.loads(response.text)
        booking = database.execute("select * from bookings").fetchone()
        self.assertEqual(response.status, 200)
        self.assertEqual(body["status"], "test")
        self.assertEqual(booking["status"], "test")
        self.assertEqual(booking["price"], 2800)

    def test_profile_includes_test_product_orders(self):
        database = memory_database()
        database.executescript(
            """
            create table users(
                id integer primary key, first_name text, last_name text, username text,
                photo_url text, created real, updated real
            );
            create table services(id integer primary key, name text);
            create table bookings(
                id integer primary key, user_id int, day text, time text, price int,
                status text, promo text, created real, service_id int
            );
            create table product_orders(
                id integer primary key, user_id int, status text, total int, created real
            );
            create table product_order_items(
                id integer primary key, order_id int, product_id int, name text,
                price int, quantity int
            );
            insert into product_orders values(3, 42, 'test', 1780, 1000);
            insert into product_order_items values(1, 3, 1, 'Крем', 890, 2);
            """
        )
        request = type(
            "ProfileRequest",
            (),
            {"query": {"initData": "verified"}},
        )()

        with (
            patch("lira_beaty.web.routes.profile.db", database),
            patch("lira_beaty.web.routes.profile.verify_init_data", return_value={"id": 42}),
        ):
            response = asyncio.run(api_profile(request))

        body = json.loads(response.text)
        self.assertEqual(response.status, 200)
        self.assertEqual(body["orders"][0]["id"], 3)
        self.assertEqual(body["orders"][0]["items"][0]["quantity"], 2)


if __name__ == "__main__":
    unittest.main()
