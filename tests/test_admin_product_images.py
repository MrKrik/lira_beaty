import importlib
import json
import unittest
from unittest.mock import AsyncMock, patch

from lira_beaty.admin import create_admin_app
from lira_beaty.infrastructure import storage

try:
    from tests._pg import TestDatabase, run
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run

products = importlib.import_module("lira_beaty.admin.products")

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def payload(response):
    return json.loads(response.text)


class FakePart:
    def __init__(self, name, data=b"", filename=None, content_type=None):
        self.name = name
        self.filename = filename
        self.content_type = content_type
        self._data = data
        self._pos = 0

    async def read_chunk(self, size=65536):
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


class FakeMultipart:
    def __init__(self, parts):
        self._parts = list(parts)

    async def next(self):
        return self._parts.pop(0) if self._parts else None


class MultipartRequest:
    def __init__(self, parts, match_info=None, content_type="multipart/form-data"):
        self.parts = parts
        self.match_info = match_info or {}
        self.content_type = content_type
        self.content_length = None

    async def multipart(self):
        return FakeMultipart(self.parts)


class ImagePart(FakePart):
    def __init__(self, data, name="image", filename="photo.jpg"):
        super().__init__(name, data, filename=filename, content_type="image/jpeg")


class JsonRequest:
    def __init__(self, body, match_info=None):
        self._body = body
        self.match_info = match_info or {}

    async def json(self):
        return self._body


class ProductImageRoutesTests(unittest.TestCase):
    def test_image_routes_registered(self):
        app = create_admin_app()
        routes = {
            (route.method, route.resource.canonical)
            for route in app.router.routes()
            if route.resource is not None
        }
        self.assertIn(("GET", "/admin/api/product-placeholder.jpg"), routes)
        self.assertIn(("POST", "/admin/api/products/{product_id}/image"), routes)
        self.assertIn(("GET", "/admin/api/products/{product_id}/image"), routes)
        self.assertIn(("DELETE", "/admin/api/products/{product_id}/image"), routes)


class ProductImageTests(unittest.TestCase):
    def setUp(self):
        self.db = TestDatabase()
        self.db.start()
        self.addCleanup(self.db.stop)
        self.db.seed(
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, image_key, active) values "
            "(1, 'Крем', 'Уход', 890, null, '🧴', '', null, null, 1)",
            "insert into products(id, name, category, price, old_price, emoji, "
            "description, sale, image_key, active) values "
            "(2, 'Шампунь', 'Волосы', 1290, null, '🫧', '', null, "
            "'products/2/old.jpg', 1)",
        )

    def image_key(self, product_id):
        return self.db.scalar(
            "select image_key from products where id=:id", {"id": product_id}
        )

    def upload(self, product_id, parts, content_type="multipart/form-data"):
        request = MultipartRequest(
            parts,
            match_info={"product_id": str(product_id)},
            content_type=content_type,
        )
        return run(products.product_image_upload(request))

    def test_list_returns_image_urls_without_storage_keys(self):
        response = run(products.products_list(object()))
        self.assertEqual(response.status, 200)
        items = {item["id"]: item for item in payload(response)["items"]}
        self.assertFalse(items[1]["has_image"])
        self.assertEqual(items[1]["image_url"], "/admin/api/product-placeholder.jpg")
        self.assertTrue(items[2]["has_image"])
        self.assertEqual(items[2]["image_url"], "/admin/api/products/2/image")
        self.assertNotIn("image_key", items[1])
        self.assertNotIn("image_key", items[2])

    def test_create_and_update_return_image_fields(self):
        created = run(
            products.product_create(
                JsonRequest({"name": "Новый", "category": "Уход", "price": 10})
            )
        )
        self.assertEqual(created.status, 201)
        item = payload(created)["item"]
        self.assertFalse(item["has_image"])
        self.assertEqual(item["image_url"], "/admin/api/product-placeholder.jpg")
        self.assertNotIn("image_key", item)

    def test_placeholder_serves_bundled_jpeg(self):
        response = run(products.product_image_placeholder(None))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/jpeg")
        self.assertEqual(response.body, products.PLACEHOLDER_PATH.read_bytes())
        self.assertTrue(response.body.startswith(b"\xff\xd8\xff"))

    def test_upload_valid_jpeg_saves_key_and_returns_item(self):
        upload = AsyncMock()
        delete = AsyncMock()
        with (
            patch.object(products.storage, "upload_image", upload),
            patch.object(products.storage, "delete_image_quiet", delete),
        ):
            response = self.upload(
                1,
                [
                    FakePart("other", b"ignored"),
                    ImagePart(JPEG),
                ],
            )
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertTrue(data["ok"])
        self.assertEqual(data["message"], "Изображение загружено")
        item = data["item"]
        self.assertTrue(item["has_image"])
        self.assertEqual(item["image_url"], "/admin/api/products/1/image")
        self.assertNotIn("image_key", item)
        key = self.image_key(1)
        self.assertRegex(key, r"^products/1/[0-9a-f]{32}\.jpg$")
        upload.assert_awaited_once_with(key, JPEG, "image/jpeg")
        delete.assert_not_awaited()

    def test_upload_replaces_old_image_and_deletes_previous_object(self):
        upload = AsyncMock()
        delete = AsyncMock()
        with (
            patch.object(products.storage, "upload_image", upload),
            patch.object(products.storage, "delete_image_quiet", delete),
        ):
            response = self.upload(2, [ImagePart(PNG, filename="new.png")])
        self.assertEqual(response.status, 200)
        key = self.image_key(2)
        self.assertRegex(key, r"^products/2/[0-9a-f]{32}\.png$")
        upload.assert_awaited_once_with(key, PNG, "image/png")
        delete.assert_awaited_once_with("products/2/old.jpg")

    def test_upload_requires_multipart_and_image_field(self):
        with patch.object(products.storage, "upload_image", AsyncMock()) as upload:
            response = self.upload(1, [ImagePart(JPEG)], content_type="application/json")
            self.assertEqual(response.status, 400)
            self.assertIn("multipart", payload(response)["error"])

            response = self.upload(1, [FakePart("text", b"hi")])
            self.assertEqual(response.status, 400)
            self.assertIn("image", payload(response)["error"])

            response = self.upload(1, [ImagePart(b"")])
            self.assertEqual(response.status, 400)
            self.assertIn("пустой", payload(response)["error"])
        upload.assert_not_awaited()

    def test_upload_rejects_non_image_bytes(self):
        with patch.object(products.storage, "upload_image", AsyncMock()) as upload:
            response = self.upload(1, [ImagePart(b"not an image")])
        self.assertEqual(response.status, 400)
        self.assertIn("JPEG", payload(response)["error"])
        upload.assert_not_awaited()

    def test_upload_rejects_too_large_file(self):
        with (
            patch.object(products.storage, "max_image_bytes", return_value=8),
            patch.object(products.storage, "upload_image", AsyncMock()) as upload,
        ):
            response = self.upload(1, [ImagePart(JPEG)])
        self.assertEqual(response.status, 413)
        self.assertIn("8 байт", payload(response)["error"])
        upload.assert_not_awaited()

    def test_upload_missing_product_returns_404_without_saving(self):
        upload = AsyncMock()
        delete = AsyncMock()
        with (
            patch.object(products.storage, "upload_image", upload),
            patch.object(products.storage, "delete_image_quiet", delete),
        ):
            response = self.upload(999, [ImagePart(JPEG)])
        self.assertEqual(response.status, 404)
        upload.assert_not_awaited()
        delete.assert_awaited_once()

    def test_upload_storage_errors_return_503_and_502(self):
        with patch.object(
            products.storage,
            "upload_image",
            AsyncMock(side_effect=storage.StorageUnavailable("down")),
        ):
            response = self.upload(1, [ImagePart(JPEG)])
        self.assertEqual(response.status, 503)
        self.assertEqual(self.image_key(1), None)

        with patch.object(
            products.storage,
            "upload_image",
            AsyncMock(side_effect=storage.StorageError("denied")),
        ):
            response = self.upload(1, [ImagePart(JPEG)])
        self.assertEqual(response.status, 502)
        self.assertEqual(self.image_key(1), None)

    def test_delete_clears_key_and_removes_object(self):
        delete = AsyncMock()
        with patch.object(products.storage, "delete_image_quiet", delete):
            response = run(
                products.product_image_delete(
                    MultipartRequest([], match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 200)
        item = payload(response)["item"]
        self.assertFalse(item["has_image"])
        self.assertEqual(item["image_url"], "/admin/api/product-placeholder.jpg")
        self.assertIsNone(self.image_key(2))
        delete.assert_awaited_once_with("products/2/old.jpg")

    def test_delete_without_image_is_ok_and_missing_product_404(self):
        delete = AsyncMock()
        with patch.object(products.storage, "delete_image_quiet", delete):
            response = run(
                products.product_image_delete(
                    MultipartRequest([], match_info={"product_id": "1"})
                )
            )
            self.assertEqual(response.status, 200)
            self.assertFalse(payload(response)["item"]["has_image"])
            delete.assert_not_awaited()

            response = run(
                products.product_image_delete(
                    MultipartRequest([], match_info={"product_id": "999"})
                )
            )
        self.assertEqual(response.status, 404)

    def test_preview_returns_image_from_storage(self):
        with patch.object(
            products.storage, "get_image", AsyncMock(return_value=JPEG)
        ) as get:
            response = run(
                products.product_image(
                    MultipartRequest([], match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, JPEG)
        self.assertEqual(response.content_type, "image/jpeg")
        get.assert_awaited_once_with("products/2/old.jpg")

    def test_preview_errors(self):
        no_image = run(
            products.product_image(
                MultipartRequest([], match_info={"product_id": "1"})
            )
        )
        self.assertEqual(no_image.status, 404)

        missing_product = run(
            products.product_image(
                MultipartRequest([], match_info={"product_id": "999"})
            )
        )
        self.assertEqual(missing_product.status, 404)

        with patch.object(
            products.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageNotFound("nope")),
        ):
            response = run(
                products.product_image(
                    MultipartRequest([], match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 404)

        with patch.object(
            products.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageUnavailable("down")),
        ):
            response = run(
                products.product_image(
                    MultipartRequest([], match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 503)

        with patch.object(
            products.storage,
            "get_image",
            AsyncMock(side_effect=storage.StorageError("denied")),
        ):
            response = run(
                products.product_image(
                    MultipartRequest([], match_info={"product_id": "2"})
                )
            )
        self.assertEqual(response.status, 502)


if __name__ == "__main__":
    unittest.main()
