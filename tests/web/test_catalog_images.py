import importlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from lira_beaty.infrastructure import storage
from lira_beaty.web.app import create_app
from lira_beaty.web.routes import catalog

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "lira_beaty" / "web" / "static"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class CatalogImageTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        self.db.seed(
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, image_key, active) values "
            "(1, 'Крем', 'Уход', 890, 1090, '🧴', 'Описание', null, null, 1)",
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, image_key, active) values "
            "(2, 'Шампунь', 'Волосы', 1290, null, '🫧', '', null, "
            "'products/2/pic.png', 1)",
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, image_key, active) values "
            "(3, 'Скрытый', 'Волосы', 100, null, '📦', '', null, "
            "'products/3/hidden.jpg', 0)",
        )

    def test_products_include_image_urls_and_placeholder(self):
        response = run(catalog.api_products(SimpleNamespace(query={})))
        self.assertEqual(response.status, 200)
        data = json.loads(response.text)
        items = {item["id"]: item for item in data["products"]}
        self.assertEqual(set(items), {1, 2})
        self.assertNotIn("image_key", items[1])
        self.assertNotIn("image_key", items[2])
        self.assertFalse(items[1]["has_image"])
        self.assertEqual(items[1]["image_url"], "/static/product-placeholder.jpg")
        self.assertTrue(items[2]["has_image"])
        self.assertEqual(items[2]["image_url"], "/api/products/2/image")

    def test_product_image_returns_bytes_with_detected_type(self):
        with patch.object(
            catalog.storage, "get_image", AsyncMock(return_value=PNG)
        ) as get:
            response = run(
                catalog.api_product_image(
                    SimpleNamespace(match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, PNG)
        self.assertEqual(response.content_type, "image/png")
        self.assertEqual(response.headers["Cache-Control"], "public, max-age=300")
        get.assert_awaited_once_with("products/2/pic.png")

    def test_product_image_errors(self):
        no_image = run(
            catalog.api_product_image(SimpleNamespace(match_info={"product_id": "1"}))
        )
        self.assertEqual(no_image.status, 404)

        bad_id = run(
            catalog.api_product_image(SimpleNamespace(match_info={"product_id": "abc"}))
        )
        self.assertEqual(bad_id.status, 404)

        with patch.object(
            catalog.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageNotFound("nope")),
        ):
            missing = run(
                catalog.api_product_image(
                    SimpleNamespace(match_info={"product_id": "2"})
                )
            )
        self.assertEqual(missing.status, 404)

        with patch.object(
            catalog.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageUnavailable("down")),
        ):
            unavailable = run(
                catalog.api_product_image(
                    SimpleNamespace(match_info={"product_id": "2"})
                )
            )
        self.assertEqual(unavailable.status, 503)

        with patch.object(
            catalog.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageError("denied")),
        ):
            failed = run(
                catalog.api_product_image(
                    SimpleNamespace(match_info={"product_id": "2"})
                )
            )
        self.assertEqual(failed.status, 502)

    def test_placeholder_file_is_jpeg(self):
        data = (STATIC_DIR / "product-placeholder.jpg").read_bytes()
        self.assertTrue(data.startswith(b"\xff\xd8\xff"))
        self.assertEqual(storage.detect_image_type(data), ("image/jpeg", "jpg"))

    def test_http_products_image_and_placeholder_routes(self):
        async def scenario():
            app = create_app(None, STATIC_DIR)
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                products_resp = await client.get("/api/products")
                products = await products_resp.json()
                by_id = {item["id"]: item for item in products["products"]}
                self.assertEqual(
                    by_id[1]["image_url"], "/static/product-placeholder.jpg"
                )
                self.assertEqual(by_id[2]["image_url"], "/api/products/2/image")

                placeholder = await client.get("/static/product-placeholder.jpg")
                self.assertEqual(placeholder.status, 200)
                self.assertEqual(placeholder.content_type, "image/jpeg")
                placeholder_bytes = await placeholder.read()
                self.assertTrue(placeholder_bytes.startswith(b"\xff\xd8\xff"))

                with patch.object(
                    catalog.storage, "get_image", AsyncMock(return_value=JPEG)
                ):
                    image = await client.get("/api/products/2/image")
                    self.assertEqual(image.status, 200)
                    self.assertEqual(image.content_type, "image/jpeg")
                    self.assertEqual(await image.read(), JPEG)

                missing = await client.get("/api/products/1/image")
                self.assertEqual(missing.status, 404)
                self.assertEqual(
                    (await missing.json())["error"], "У товара нет изображения"
                )
            finally:
                await client.close()

        run(scenario())


if __name__ == "__main__":
    unittest.main()
