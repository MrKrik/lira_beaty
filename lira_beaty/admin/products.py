"""Товары в админ-панели: список, создание и редактирование карточек."""

from aiohttp import web
from sqlalchemy import func, select

from ..infrastructure import database
from ..infrastructure.models import Product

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
    Product.active,
)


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
    return dict(row) if row else None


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
    async with database.session_scope() as session:
        rows = (
            await session.execute(
                select(*_PRODUCT_COLUMNS).order_by(
                    Product.active.desc(),
                    func.lower(Product.category),
                    Product.id,
                )
            )
        ).mappings().all()
    items = [dict(row) for row in rows]
    return web.json_response(
        {
            "items": items,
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
    async with database.session_scope() as session:
        product = Product(**data)
        session.add(product)
        await session.flush()
        item = await _product_row(session, product.id)
    return web.json_response({"ok": True, "item": item}, status=201)


async def product_update(request: web.Request) -> web.Response:
    product_id = _int_id(request.match_info.get("product_id"))
    if not product_id:
        return _err("Товар не найден", 404)
    async with database.session_scope() as session:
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
            for key, value in data.items():
                setattr(product, key, value)
            await session.flush()
        item = await _product_row(session, product_id)
    return web.json_response({"ok": True, "item": item})
