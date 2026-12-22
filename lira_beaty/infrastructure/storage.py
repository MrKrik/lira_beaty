"""S3-совместимое хранилище (MinIO) для картинок товаров.

Настройки читаются из модуля :mod:`config` в момент вызова, чтобы тесты и
лаунчер могли менять их без перезапуска. Клиент boto3 один на процесс и
пересоздаётся при смене настроек. Все сетевые вызовы синхронные и уводятся
в отдельный поток через ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from typing import Any

from . import config
from .logging_setup import get_logger

logger = get_logger(__name__)

try:  # пакет может отсутствовать в урезанном окружении
    import boto3
    from botocore.config import Config as BotoConfig
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:  # pragma: no cover - зависит от окружения
    boto3 = None
    BotoConfig = None

    class BotoCoreError(Exception):
        """Заглушка, если botocore не установлен."""

    class ClientError(Exception):
        """Заглушка, если botocore не установлен."""

        def __init__(self, message: str = "", response: dict | None = None):
            super().__init__(message)
            self.response = response or {}


class StorageError(RuntimeError):
    """Ошибка S3-хранилища."""


class StorageUnavailable(StorageError):
    """Хранилище не настроено или недоступно."""


class StorageNotFound(StorageError):
    """Объект в хранилище не найден."""


class ImageValidationError(ValueError):
    """Файл не является поддерживаемым изображением."""


class ImageTooLarge(ImageValidationError):
    """Файл превышает допустимый размер."""


DEFAULT_MAX_IMAGE_BYTES = 5 * 1024 * 1024

_CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}

_client_lock = threading.Lock()
_client: Any = None
_client_key: tuple | None = None
_ready_buckets: set[str] = set()


def _settings() -> tuple[str, str, str, str, str, float]:
    """Снимок настроек S3 из модуля config на момент вызова."""
    endpoint = str(getattr(config, "S3_ENDPOINT", "") or "").strip().rstrip("/")
    access_key = str(getattr(config, "S3_ACCESS_KEY", "") or "").strip()
    secret_key = str(getattr(config, "S3_SECRET_KEY", "") or "").strip()
    bucket = str(getattr(config, "S3_BUCKET", "") or "").strip() or "lira-beauty"
    region = str(getattr(config, "S3_REGION", "") or "").strip() or "us-east-1"
    try:
        timeout = float(getattr(config, "S3_TIMEOUT", 5.0) or 5.0)
    except (TypeError, ValueError):
        timeout = 5.0
    return endpoint, access_key, secret_key, bucket, region, timeout


def storage_enabled() -> bool:
    """Хранилище настроено и пакет boto3 доступен."""
    return bool(_settings()[0]) and boto3 is not None


def reset_client() -> None:
    """Сбрасывает кэш клиента и служебных флагов (используется в тестах)."""
    global _client, _client_key
    with _client_lock:
        old = _client
        _client = None
        _client_key = None
        _ready_buckets.clear()
    close = getattr(old, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def make_key(prefix: str, extension: str) -> str:
    """Новый уникальный ключ объекта: ``<prefix>/<uuid>.<ext>``."""
    clean_prefix = prefix.strip("/")
    ext = extension.lstrip(".").lower() or "bin"
    return f"{clean_prefix}/{uuid.uuid4().hex}.{ext}" if clean_prefix else f"{uuid.uuid4().hex}.{ext}"


def detect_image_type(data: bytes) -> tuple[str, str] | None:
    """Определяет MIME-тип и расширение по сигнатуре байтов."""
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def content_type_for_key(key: str) -> str:
    """MIME-тип по расширению ключа (запасной вариант)."""
    ext = (key or "").rsplit(".", 1)[-1].lower() if "." in (key or "") else ""
    return _CONTENT_TYPES.get(ext, "application/octet-stream")


def max_image_bytes() -> int:
    try:
        value = int(getattr(config, "MAX_PRODUCT_IMAGE_BYTES", DEFAULT_MAX_IMAGE_BYTES))
    except (TypeError, ValueError):
        value = DEFAULT_MAX_IMAGE_BYTES
    return value if value > 0 else DEFAULT_MAX_IMAGE_BYTES


def format_size(limit: int) -> str:
    if limit >= 1024 * 1024:
        return f"{limit / (1024 * 1024):g} МБ"
    if limit >= 1024:
        return f"{limit / 1024:g} КБ"
    return f"{limit} байт"


def validate_image_bytes(data: bytes, max_bytes: int | None = None) -> tuple[str, str]:
    """Проверяет размер и сигнатуру изображения, возвращает (mime, ext)."""
    limit = max_image_bytes() if max_bytes is None else int(max_bytes)
    if not data:
        raise ImageValidationError("Файл пустой")
    if len(data) > limit:
        raise ImageTooLarge(
            f"Файл слишком большой: максимум {format_size(limit)}"
        )
    detected = detect_image_type(data)
    if detected is None:
        raise ImageValidationError(
            "Поддерживаются изображения JPEG, PNG, WebP и GIF"
        )
    return detected


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None) or {}
    error = response.get("Error") or {}
    code = error.get("Code")
    if code:
        return str(code)
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return str(status) if status else ""


def _error_status(exc: Exception) -> int | None:
    response = getattr(exc, "response", None) or {}
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _short_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= 260 else text[:257] + "…"


def _translate(exc: Exception) -> StorageError:
    """Преобразует ошибку boto3 в понятное исключение хранилища."""
    if isinstance(exc, StorageError):
        return exc
    code = _error_code(exc).lower()
    status = _error_status(exc)
    detail = _short_error(exc)
    if code in ("nosuchkey", "nosuchbucket", "notfound", "404") or status == 404:
        return StorageNotFound(f"Объект не найден в S3: {detail}")
    if isinstance(exc, BotoCoreError) or (status is not None and status >= 500):
        return StorageUnavailable(f"Хранилище изображений недоступно: {detail}")
    if code in ("accessdenied", "invalidaccesskeyid", "signaturedoesnotmatch", "forbidden") or status in (401, 403):
        return StorageError(f"Доступ к хранилищу изображений запрещён: {detail}")
    return StorageError(f"Ошибка хранилища изображений: {detail}")


def _get_client():
    global _client, _client_key
    if boto3 is None:
        raise StorageUnavailable(
            "Не установлен пакет boto3. Выполните: pip install -r requirements.txt"
        )
    settings = _settings()
    endpoint, access_key, secret_key, _bucket, region, timeout = settings
    if not endpoint:
        raise StorageUnavailable(
            "S3-хранилище не настроено (пустой S3_ENDPOINT)"
        )
    with _client_lock:
        if _client is not None and _client_key == settings:
            return _client
        old = _client
        try:
            _client = boto3.client(
                "s3",
                endpoint_url=endpoint,
                aws_access_key_id=access_key or None,
                aws_secret_access_key=secret_key or None,
                region_name=region,
                config=BotoConfig(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=timeout,
                    read_timeout=timeout,
                    retries={"max_attempts": 1, "mode": "standard"},
                ),
            )
        except Exception as exc:
            _client = None
            _client_key = None
            raise StorageUnavailable(
                f"Не удалось создать S3-клиент: {_short_error(exc)}"
            ) from exc
        _client_key = settings
        _ready_buckets.clear()
    close = getattr(old, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass
    return _client


def _ensure_bucket(client=None) -> str:
    """Проверяет бакет и создаёт его при отсутствии (кэширует готовность)."""
    client = client or _get_client()
    _endpoint, _access, _secret, bucket, _region, _timeout = _settings()
    if bucket in _ready_buckets:
        return bucket
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as exc:
        code = _error_code(exc)
        status = _error_status(exc)
        if code in ("404", "NoSuchBucket", "NotFound") or status == 404:
            try:
                client.create_bucket(Bucket=bucket)
            except ClientError as create_exc:
                if _error_code(create_exc) not in (
                    "BucketAlreadyOwnedByYou",
                    "BucketAlreadyExists",
                ):
                    raise _translate(create_exc) from create_exc
        else:
            raise _translate(exc) from exc
    except BotoCoreError as exc:
        raise _translate(exc) from exc
    with _client_lock:
        _ready_buckets.add(bucket)
    return bucket


def _upload_sync(key: str, data: bytes, content_type: str) -> str:
    if not key:
        raise StorageError("Не задан ключ объекта")
    client = _get_client()
    bucket = _ensure_bucket(client)
    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=content_type or "application/octet-stream",
        )
    except (ClientError, BotoCoreError) as exc:
        raise _translate(exc) from exc
    return key


def _get_sync(key: str) -> bytes:
    if not key:
        raise StorageNotFound("Ключ изображения не задан")
    client = _get_client()
    bucket = _ensure_bucket(client)
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except (ClientError, BotoCoreError) as exc:
        translated = _translate(exc)
        if isinstance(translated, StorageNotFound):
            raise translated from exc
        raise translated from exc
    body = response.get("Body")
    try:
        data = body.read() if body is not None else b""
    except (ClientError, BotoCoreError) as exc:
        raise _translate(exc) from exc
    finally:
        close = getattr(body, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
    return bytes(data or b"")


def _delete_sync(key: str) -> None:
    if not key:
        return
    client = _get_client()
    bucket = _ensure_bucket(client)
    try:
        client.delete_object(Bucket=bucket, Key=key)
    except (ClientError, BotoCoreError) as exc:
        code = _error_code(exc).lower()
        if code in ("nosuchkey", "nosuchbucket", "notfound", "404") or _error_status(exc) == 404:
            return
        raise _translate(exc) from exc


async def upload_image(
    key: str, data: bytes, content_type: str = "application/octet-stream"
) -> str:
    """Загружает объект в S3 (лениво создавая бакет) и возвращает ключ."""
    return await asyncio.to_thread(_upload_sync, key, data, content_type)


async def get_image(key: str) -> bytes:
    """Читает объект из S3. Отсутствие объекта — :class:`StorageNotFound`."""
    return await asyncio.to_thread(_get_sync, key)


async def delete_image(key: str) -> None:
    """Удаляет объект из S3; отсутствие объекта ошибкой не считается."""
    await asyncio.to_thread(_delete_sync, key)


async def delete_image_quiet(key: str | None) -> None:
    """Best-effort удаление: любые ошибки только логируются."""
    if not key:
        return
    try:
        await delete_image(key)
    except Exception as exc:
        logger.warning("s3_delete_failed", key=key, error=str(exc))


def check() -> dict:
    """Проверка доступности хранилища для диагностики (не для /health)."""
    if boto3 is None:
        return {"ok": False, "detail": "пакет boto3 не установлен"}
    endpoint, _access, _secret, bucket, _region, _timeout = _settings()
    if not endpoint:
        return {"ok": False, "detail": "S3_ENDPOINT не задан"}
    try:
        client = _get_client()
        _ensure_bucket(client)
        client.list_objects_v2(Bucket=bucket, MaxKeys=1)
    except Exception as exc:
        return {"ok": False, "detail": _short_error(exc)}
    return {"ok": True, "detail": f"бакет {bucket} доступен по адресу {endpoint}"}


__all__ = [
    "DEFAULT_MAX_IMAGE_BYTES",
    "ImageTooLarge",
    "ImageValidationError",
    "StorageError",
    "StorageNotFound",
    "StorageUnavailable",
    "check",
    "content_type_for_key",
    "delete_image",
    "delete_image_quiet",
    "detect_image_type",
    "format_size",
    "get_image",
    "make_key",
    "max_image_bytes",
    "reset_client",
    "storage_enabled",
    "upload_image",
    "validate_image_bytes",
]
