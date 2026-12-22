"""Товары в админ-панели: список, создание, редактирование и картинки в S3."""

from pathlib import Path

from aiohttp import web
from sqlalchemy import func, select

from ..infrastructure import database, storage
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.models import Product
from .categories import _category_items, ensure_category

logger = get_logger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"
PLACEHOLDER_PATH = STATIC_DIR / "product-placeholder.jpg"
ADMIN_PLACEHOLDER_URL = "/admin/api/product-placeholder.jpg"

MAX_NAME = 200
MAX_CATEGORY = 100
MAX_EMOJI = 16
MAX_DESCRIPTION = 1000
MAX_SALE = 60
MAX_PRICE = 100_000_000
DEFAULT_EMOJI = "🛍️"

_PRODUCT_COLUMNS = (
    Product.id,
    Product.name,
    Product.category,
    Product.price,
    Product.old_price,
    Product.emoji,
    Product.description,
    Product.sale,
    Product.image_key,
    Product.active,
)


def _decorate(item: dict) -> dict:
    """Добавляет к строке товара поля картинки для админ-панели."""
    row = dict(item)
    key = row.pop("image_key", None)
    if key:
        row["image_url"] = f"/admin/api/products/{row['id']}/image"
        row["has_image"] = True
    else:
        row["image_url"] = ADMIN_PLACEHOLDER_URL
        row["has_image"] = False
    return row


def _err(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def _json_body(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def _int_id(raw) -> int:
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


async def _product_row(session, product_id: int) -> dict | None:
    row = (
        await session.execute(
            select(*_PRODUCT_COLUMNS).where(Product.id == product_id)
        )
    ).mappings().first()
    return _decorate(row) if row else None


def _parse_text(value, label: str, max_len: int, required: bool = False) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"{label}: ожидается строка")
    if required and not text:
        raise ValueError(f"{label}: обязательное поле")
    if len(text) > max_len:
        raise ValueError(f"{label}: не длиннее {max_len} символов")
    return text


def _parse_price(value, label: str, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label}: ожидается целое число")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: ожидается целое число")
        try:
            number = int(text)
        except ValueError:
            raise ValueError(f"{label}: ожидается целое число") from None
    else:
        raise ValueError(f"{label}: ожидается целое число")
    if number < minimum or number > MAX_PRICE:
        raise ValueError(f"{label}: допустимо от {minimum} до {MAX_PRICE}")
    return number


def _parse_old_price(value) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    number = _parse_price(value, "Старая цена")
    return number if number > 0 else None


def _parse_active(value, default: int = 1) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in (0, 1):
        return value
    if isinstance(value, str) and value.strip().lower() in ("0", "1", "true", "false"):
        return 1 if value.strip().lower() in ("1", "true") else 0
    raise ValueError("Статус: ожидается 1 (в каталоге) или 0 (скрыт)")


def _validate_product(body: dict, existing: dict | None = None) -> dict:
    """Проверяет поля товара. При existing обновляет только переданные ключи."""
    data: dict = {}
    if existing is None or "name" in body:
        data["name"] = _parse_text(
            body.get("name"), "Название", MAX_NAME, required=True
        )
    if existing is None or "category" in body:
        data["category"] = _parse_text(
            body.get("category"), "Категория", MAX_CATEGORY, required=True
        )
    if existing is None or "price" in body:
        data["price"] = _parse_price(body.get("price"), "Цена")
    if existing is None or "old_price" in body:
        data["old_price"] = _parse_old_price(body.get("old_price"))
    if existing is None or "emoji" in body:
        emoji = _parse_text(body.get("emoji"), "Эмодзи", MAX_EMOJI)
        data["emoji"] = emoji or DEFAULT_EMOJI
    if existing is None or "description" in body:
        data["description"] = _parse_text(
            body.get("description"), "Описание", MAX_DESCRIPTION
        )
    if existing is None or "sale" in body:
        sale = _parse_text(body.get("sale"), "Акция", MAX_SALE)
        data["sale"] = sale or None
    if existing is None or "active" in body:
        data["active"] = _parse_active(body.get("active"), default=1)
    return data


async def products_list(_: web.Request) -> web.Response:
    async with database.async_session() as session:
        rows = (
            await session.execute(
                select(*_PRODUCT_COLUMNS).order_by(
                    Product.active.desc(),
                    func.lower(Product.category),
                    Product.id,
                )
            )
        ).mappings().all()
        categories = await _category_items(session)
    items = [_decorate(row) for row in rows]
    return web.json_response(
        {
            "items": items,
            "categories": categories,
            "total": len(items),
            "active": sum(1 for item in items if item["active"]),
        }
    )


async def product_create(request: web.Request) -> web.Response:
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    try:
        data = _validate_product(body)
    except ValueError as exc:
        return _err(str(exc))
    async with database.async_session() as session:
        product = Product(**data)
        session.add(product)
        category = await ensure_category(session, product.category)
        product.category = category.name
        await session.flush()
        item = await _product_row(session, product.id)
    return web.json_response({"ok": True, "item": item}, status=201)


async def product_update(request: web.Request) -> web.Response:
    product_id = _int_id(request.match_info.get("product_id"))
    if not product_id:
        return _err("Товар не найден", 404)
    async with database.async_session() as session:
        existing = await _product_row(session, product_id)
        if not existing:
            return _err("Товар не найден", 404)
        body = await _json_body(request)
        if body is None:
            return _err("Некорректный JSON")
        try:
            data = _validate_product(body, existing)
        except ValueError as exc:
            return _err(str(exc))

        if data:
            product = await session.scalar(
                select(Product).where(Product.id == product_id).with_for_update()
            )
            if not product:
                return _err("Товар не найден", 404)
            if "category" in data:
                category = await ensure_category(session, data["category"])
                data["category"] = category.name
            for key, value in data.items():
                setattr(product, key, value)
            await session.flush()
        item = await _product_row(session, product_id)
    return web.json_response({"ok": True, "item": item})


class _UploadError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


async def product_image_placeholder(_: web.Request) -> web.Response:
    """Заглушка картинки товара для отдельного запуска админ-панели."""
    try:
        data = PLACEHOLDER_PATH.read_bytes()
    except OSError:
        return _err("Файл заглушки не найден", 404)
    return web.Response(
        body=data,
        content_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


async def _read_multipart_image(request: web.Request) -> bytes:
    """Читает поле ``image`` из multipart-запроса с ограничением размера."""
    content_type = (getattr(request, "content_type", "") or "").lower()
    if not content_type.startswith("multipart/"):
        raise _UploadError("Ожидается multipart/form-data с файлом в поле image")
    limit = storage.max_image_bytes()
    try:
        reader = await request.multipart()
    except Exception:
        raise _UploadError("Некорректные данные формы") from None

    found = False
    overflow = False
    total = 0
    chunks: list[bytes] = []
    try:
        while True:
            part = await reader.next()
            if part is None:
                break
            name = getattr(part, "name", None)
            if name != "image" or found:
                # Дочитываем лишние части, чтобы корректно завершить multipart.
                while await part.read_chunk(65536):
                    pass
                continue
            found = True
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    overflow = True
                    # Дочитываем остаток файла, чтобы не оборвать запрос.
                    while await part.read_chunk(65536):
                        pass
                    break
                chunks.append(chunk)
    except _UploadError:
        raise
    except Exception:
        raise _UploadError("Не удалось прочитать файл из формы") from None

    if not found:
        raise _UploadError("Выберите файл изображения (поле image)")
    if overflow:
        raise _UploadError(
            f"Файл слишком большой: максимум {storage.format_size(limit)}", 413
        )
    return b"".join(chunks)


def _storage_error(exc: Exception, prefix: str) -> web.Response:
    if isinstance(exc, storage.StorageUnavailable):
        return _err(f"Хранилище изображений недоступно: {exc}", 503)
    return _err(f"{prefix}: {exc}", 502)


async def product_image(request: web.Request) -> web.Response:
    """Превью картинки товара для админ-панели (cookie-auth)."""
    product_id = _int_id(request.match_info.get("product_id"))
    if not product_id:
        return _err("Товар не найден", 404)
    async with database.async_session() as session:
        row = (
            await session.execute(
                select(Product.id, Product.image_key).where(
                    Product.id == product_id
                )
            )
        ).mappings().first()
    if not row:
        return _err("Товар не найден", 404)
    key = row["image_key"]
    if not key:
        return _err("У товара нет изображения", 404)
    try:
        data = await storage.get_image(key)
    except storage.StorageNotFound:
        return _err("Изображение не найдено", 404)
    except storage.StorageError as exc:
        return _storage_error(exc, "Не удалось получить изображение")
    detected = storage.detect_image_type(data)
    content_type = detected[0] if detected else storage.content_type_for_key(key)
    return web.Response(
        body=data,
        content_type=content_type,
        headers={"Cache-Control": "no-store"},
    )


async def product_image_upload(request: web.Request) -> web.Response:
    """Загружает или заменяет картинку товара в S3 (multipart, поле image)."""
    product_id = _int_id(request.match_info.get("product_id"))
    if not product_id:
        return _err("Товар не найден", 404)
    try:
        raw = await _read_multipart_image(request)
        content_type, ext = storage.validate_image_bytes(raw)
    except _UploadError as exc:
        return _err(str(exc), exc.status)
    except storage.ImageTooLarge as exc:
        return _err(str(exc), 413)
    except storage.ImageValidationError as exc:
        return _err(str(exc), 400)

    key = storage.make_key(f"products/{product_id}", ext)
    old_key: str | None = None
    product_exists = False
    item: dict | None = None
    try:
        async with database.async_session() as session:
            product = await session.scalar(
                select(Product)
                .where(Product.id == product_id)
                .with_for_update()
            )
            if product is None:
                product_exists = False
            else:
                product_exists = True
                old_key = product.image_key
                try:
                    await storage.upload_image(key, raw, content_type)
                except storage.StorageError as exc:
                    return _storage_error(exc, "Не удалось загрузить изображение")
                product.image_key = key
                await session.flush()
                item = await _product_row(session, product_id)
    except storage.StorageError as exc:
        return _storage_error(exc, "Не удалось загрузить изображение")
    if not product_exists or item is None:
        await storage.delete_image_quiet(key)
        return _err("Товар не найден", 404)
    if old_key and old_key != key:
        await storage.delete_image_quiet(old_key)
    logger.info(
        "product_image_uploaded",
        product_id=product_id,
        content_type=content_type,
        size=len(raw),
    )
    return web.json_response(
        {"ok": True, "item": item, "message": "Изображение загружено"}
    )


async def product_image_delete(request: web.Request) -> web.Response:
    """Удаляет картинку товара из S3 и очищает ссылку в БД."""
    product_id = _int_id(request.match_info.get("product_id"))
    if not product_id:
        return _err("Товар не найден", 404)
    old_key: str | None = None
    async with database.async_session() as session:
        product = await session.scalar(
            select(Product).where(Product.id == product_id).with_for_update()
        )
        if product is None:
            return _err("Товар не найден", 404)
        old_key = product.image_key
        if old_key:
            product.image_key = None
            await session.flush()
        item = await _product_row(session, product_id)
    if old_key:
        await storage.delete_image_quiet(old_key)
    logger.info(
        "product_image_deleted", product_id=product_id, had_image=bool(old_key)
    )
    return web.json_response(
        {"ok": True, "item": item, "message": "Изображение удалено"}
    )
