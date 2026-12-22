"""Тесты S3-хранилища картинок (boto3-клиент подменяется фейком)."""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError

from lira_beaty.infrastructure import config, storage


def jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0" + b"0" * 32


def png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"0" * 32


def gif_bytes() -> bytes:
    return b"GIF89a" + b"0" * 16


def webp_bytes() -> bytes:
    return b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 16


def client_error(code: str, status: int) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "Operation",
    )


class FakeBody:
    def __init__(self, data: bytes):
        self._data = data
        self.closed = False

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        self.closed = True


class FakeS3Client:
    def __init__(
        self,
        *,
        head_error: Exception | None = None,
        create_error: Exception | None = None,
        get_error: Exception | None = None,
        put_error: Exception | None = None,
        delete_error: Exception | None = None,
        list_error: Exception | None = None,
        data: bytes = b"",
    ):
        self.head_error = head_error
        self.create_error = create_error
        self.get_error = get_error
        self.put_error = put_error
        self.delete_error = delete_error
        self.list_error = list_error
        self.data = data
        self.calls: list[tuple[str, dict]] = []
        self.closed = False
        self.last_body: FakeBody | None = None

    def head_bucket(self, **kwargs):
        self.calls.append(("head_bucket", kwargs))
        if self.head_error:
            raise self.head_error
        return {}

    def create_bucket(self, **kwargs):
        self.calls.append(("create_bucket", kwargs))
        if self.create_error:
            raise self.create_error
        return {}

    def put_object(self, **kwargs):
        self.calls.append(("put_object", kwargs))
        if self.put_error:
            raise self.put_error
        return {}

    def get_object(self, **kwargs):
        self.calls.append(("get_object", kwargs))
        if self.get_error:
            raise self.get_error
        self.last_body = FakeBody(self.data)
        return {"Body": self.last_body}

    def delete_object(self, **kwargs):
        self.calls.append(("delete_object", kwargs))
        if self.delete_error:
            raise self.delete_error
        return {}

    def list_objects_v2(self, **kwargs):
        self.calls.append(("list_objects_v2", kwargs))
        if self.list_error:
            raise self.list_error
        return {"KeyCount": 0}

    def close(self):
        self.closed = True


class ImageValidationTests(unittest.TestCase):
    def test_detect_image_type_by_magic_bytes(self):
        self.assertEqual(storage.detect_image_type(jpeg_bytes()), ("image/jpeg", "jpg"))
        self.assertEqual(storage.detect_image_type(png_bytes()), ("image/png", "png"))
        self.assertEqual(storage.detect_image_type(gif_bytes()), ("image/gif", "gif"))
        self.assertEqual(
            storage.detect_image_type(webp_bytes()), ("image/webp", "webp")
        )
        self.assertIsNone(storage.detect_image_type(b"plain text"))
        self.assertIsNone(storage.detect_image_type(b""))

    def test_validate_image_bytes_accepts_supported_formats(self):
        self.assertEqual(storage.validate_image_bytes(jpeg_bytes()), ("image/jpeg", "jpg"))
        self.assertEqual(storage.validate_image_bytes(png_bytes()), ("image/png", "png"))

    def test_validate_image_bytes_rejects_empty_and_unknown(self):
        with self.assertRaises(storage.ImageValidationError):
            storage.validate_image_bytes(b"")
        with self.assertRaises(storage.ImageValidationError):
            storage.validate_image_bytes(b"not an image")

    def test_validate_image_bytes_respects_limit(self):
        with patch.object(config, "MAX_PRODUCT_IMAGE_BYTES", 8):
            with self.assertRaises(storage.ImageTooLarge) as ctx:
                storage.validate_image_bytes(jpeg_bytes())
        self.assertIn("8 байт", str(ctx.exception))
        with patch.object(config, "MAX_PRODUCT_IMAGE_BYTES", 10_000):
            self.assertEqual(
                storage.validate_image_bytes(jpeg_bytes()), ("image/jpeg", "jpg")
            )

    def test_make_key_is_unique_and_uses_prefix(self):
        first = storage.make_key("products/5", ".JPEG")
        second = storage.make_key("products/5", "jpg")
        self.assertRegex(first, r"^products/5/[0-9a-f]{32}\.jpeg$")
        self.assertRegex(second, r"^products/5/[0-9a-f]{32}\.jpg$")
        self.assertNotEqual(first, second)
        self.assertRegex(storage.make_key("", "png"), r"^[0-9a-f]{32}\.png$")

    def test_content_type_for_key_fallback(self):
        self.assertEqual(storage.content_type_for_key("a/b.PNG"), "image/png")
        self.assertEqual(storage.content_type_for_key("a/b.webp"), "image/webp")
        self.assertEqual(
            storage.content_type_for_key("a/b.bin"), "application/octet-stream"
        )


class StorageClientTests(unittest.TestCase):
    def setUp(self):
        storage.reset_client()
        self.addCleanup(storage.reset_client)
        self.settings = [
            patch.object(config, "S3_ENDPOINT", "http://127.0.0.1:9000/"),
            patch.object(config, "S3_ACCESS_KEY", "key"),
            patch.object(config, "S3_SECRET_KEY", "secret"),
            patch.object(config, "S3_BUCKET", "test-bucket"),
            patch.object(config, "S3_REGION", "us-east-1"),
            patch.object(config, "S3_TIMEOUT", 2.0),
        ]
        for patcher in self.settings:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_storage_enabled_depends_on_endpoint_and_boto3(self):
        self.assertTrue(storage.storage_enabled())
        with patch.object(config, "S3_ENDPOINT", "   "):
            self.assertFalse(storage.storage_enabled())
        with patch.object(config, "S3_ENDPOINT", ""):
            with self.assertRaises(storage.StorageUnavailable):
                asyncio.run(storage.upload_image("k", b"x", "image/jpeg"))

    def test_upload_creates_missing_bucket_and_uses_path_style(self):
        fake = FakeS3Client(head_error=client_error("404", 404))
        with patch.object(storage.boto3, "client", return_value=fake) as factory:
            key = asyncio.run(
                storage.upload_image("products/1/a.jpg", jpeg_bytes(), "image/jpeg")
            )
            asyncio.run(
                storage.upload_image("products/1/b.jpg", jpeg_bytes(), "image/jpeg")
            )
        self.assertEqual(key, "products/1/a.jpg")
        # Клиент создаётся один раз; бакет проверяется один раз и кэшируется.
        self.assertEqual(factory.call_count, 1)
        kwargs = factory.call_args.kwargs
        self.assertEqual(kwargs["endpoint_url"], "http://127.0.0.1:9000")
        self.assertEqual(kwargs["aws_access_key_id"], "key")
        self.assertEqual(kwargs["aws_secret_access_key"], "secret")
        self.assertEqual(kwargs["region_name"], "us-east-1")
        self.assertEqual(kwargs["config"].s3, {"addressing_style": "path"})
        names = [name for name, _ in fake.calls]
        self.assertEqual(
            names,
            [
                "head_bucket",
                "create_bucket",
                "put_object",
                "put_object",
            ],
        )
        self.assertEqual(fake.calls[1][1], {"Bucket": "test-bucket"})
        put = fake.calls[2][1]
        self.assertEqual(put["Bucket"], "test-bucket")
        self.assertEqual(put["Key"], "products/1/a.jpg")
        self.assertEqual(put["ContentType"], "image/jpeg")
        self.assertEqual(put["Body"], jpeg_bytes())

    def test_upload_ignores_bucket_already_owned(self):
        fake = FakeS3Client(
            head_error=client_error("404", 404),
            create_error=client_error("BucketAlreadyOwnedByYou", 409),
        )
        with patch.object(storage.boto3, "client", return_value=fake):
            asyncio.run(storage.upload_image("k.jpg", jpeg_bytes(), "image/jpeg"))
        self.assertEqual([n for n, _ in fake.calls].count("create_bucket"), 1)

    def test_get_image_returns_bytes_and_closes_body(self):
        fake = FakeS3Client(data=png_bytes())
        with patch.object(storage.boto3, "client", return_value=fake):
            data = asyncio.run(storage.get_image("products/1/a.png"))
        self.assertEqual(data, png_bytes())
        self.assertIsNotNone(fake.last_body)
        self.assertTrue(fake.last_body.closed)

    def test_get_image_translates_not_found_and_errors(self):
        fake = FakeS3Client(get_error=client_error("NoSuchKey", 404))
        with patch.object(storage.boto3, "client", return_value=fake):
            with self.assertRaises(storage.StorageNotFound):
                asyncio.run(storage.get_image("missing.jpg"))

        fake = FakeS3Client(get_error=client_error("AccessDenied", 403))
        storage.reset_client()
        with patch.object(storage.boto3, "client", return_value=fake):
            with self.assertRaises(storage.StorageError) as ctx:
                asyncio.run(storage.get_image("secret.jpg"))
        self.assertNotIsInstance(ctx.exception, storage.StorageUnavailable)

        fake = FakeS3Client(get_error=client_error("InternalError", 500))
        storage.reset_client()
        with patch.object(storage.boto3, "client", return_value=fake):
            with self.assertRaises(storage.StorageUnavailable):
                asyncio.run(storage.get_image("broken.jpg"))

    def test_upload_translates_storage_errors(self):
        fake = FakeS3Client(put_error=client_error("AccessDenied", 403))
        with patch.object(storage.boto3, "client", return_value=fake):
            with self.assertRaises(storage.StorageError):
                asyncio.run(
                    storage.upload_image("a.jpg", jpeg_bytes(), "image/jpeg")
                )

    def test_delete_image_is_idempotent(self):
        fake = FakeS3Client(delete_error=client_error("NoSuchKey", 404))
        with patch.object(storage.boto3, "client", return_value=fake):
            asyncio.run(storage.delete_image("missing.jpg"))
        self.assertIn("delete_object", [n for n, _ in fake.calls])

    def test_delete_image_quiet_swallows_errors(self):
        with patch.object(
            storage,
            "delete_image",
            side_effect=storage.StorageUnavailable("down"),
        ):
            asyncio.run(storage.delete_image_quiet("a.jpg"))
            asyncio.run(storage.delete_image_quiet(None))

    def test_check_reports_ok_and_failures(self):
        fake = FakeS3Client()
        with patch.object(storage.boto3, "client", return_value=fake):
            result = storage.check()
        self.assertTrue(result["ok"])
        self.assertIn("test-bucket", result["detail"])

        fake = FakeS3Client(list_error=client_error("AccessDenied", 403))
        storage.reset_client()
        with patch.object(storage.boto3, "client", return_value=fake):
            result = storage.check()
        self.assertFalse(result["ok"])
        self.assertIn("AccessDenied", result["detail"])

        with patch.object(config, "S3_ENDPOINT", ""):
            result = storage.check()
        self.assertFalse(result["ok"])
        self.assertIn("S3_ENDPOINT", result["detail"])

    def test_client_is_recreated_when_settings_change(self):
        first = FakeS3Client()
        second = FakeS3Client()
        with patch.object(
            storage.boto3, "client", side_effect=[first, second]
        ) as factory:
            with patch.object(config, "S3_BUCKET", "bucket-one"):
                asyncio.run(storage.upload_image("a.jpg", jpeg_bytes(), "image/jpeg"))
            with patch.object(config, "S3_BUCKET", "bucket-two"):
                asyncio.run(storage.upload_image("b.jpg", jpeg_bytes(), "image/jpeg"))
        self.assertEqual(factory.call_count, 2)
        self.assertTrue(first.closed)
        self.assertFalse(second.closed)
        self.assertEqual(first.calls[0][1]["Bucket"], "bucket-one")
        self.assertEqual(second.calls[0][1]["Bucket"], "bucket-two")


if __name__ == "__main__":
    unittest.main()
