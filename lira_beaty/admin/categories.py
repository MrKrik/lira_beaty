"""Категории товаров в админ-панели: создание, переименование, удаление."""

from aiohttp import web
from sqlalchemy import delete, func, select, update

from ..infrastructure import database
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.models import Product, ProductCategory

logger = get_logger(__name__)

MAX_NAME = 100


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


def _parse_name(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Название категории: ожидается строка")
    name = value.strip()
    if not name:
        raise ValueError("Название категории: обязательное поле")
    if len(name) > MAX_NAME:
        raise ValueError(f"Название категории: не длиннее {MAX_NAME} символов")
    return name


async def ensure_category(session, raw_name: str) -> ProductCategory:
    """Возвращает категорию по имени (без учёта регистра), создавая её при необходимости."""
    name = (raw_name or "").strip()
    existing = await session.scalar(
        select(ProductCategory).where(
            func.lower(ProductCategory.name) == name.casefold()
        )
    )
    if existing is not None:
        return existing
    category = ProductCategory(name=name)
    session.add(category)
    await session.flush()
    return category


async def _category_items(session) -> list[dict]:
    rows = (
        await session.execute(
            select(ProductCategory).order_by(func.lower(ProductCategory.name))
        )
    ).scalars().all()
    stats: dict[str, tuple[int, int]] = {}
    for name, total, active in (
        await session.execute(
            select(
                Product.category,
                func.count(Product.id),
                func.coalesce(func.sum(Product.active), 0),
            ).group_by(Product.category)
        )
    ).all():
        key = str(name or "").strip().casefold()
        prev_total, prev_active = stats.get(key, (0, 0))
        stats[key] = (prev_total + int(total or 0), prev_active + int(active or 0))
    items: dict[str, dict] = {}
    for row in rows:
        total, active = stats.get(row.name.strip().casefold(), (0, 0))
        items[row.name.strip().casefold()] = {
            "id": row.id,
            "name": row.name,
            "total": total,
            "active": active,
        }
    # Товары, добавленные в обход админки (сиды, импорт, тесты), тоже видны
    # как категории, даже если строки в product_categories ещё нет.
    product_categories = {
        (row.category or "").strip()
        for row in (
            await session.execute(select(Product.category).distinct())
        ).all()
        if (row.category or "").strip()
    }
    for name in product_categories:
        key = name.casefold()
        if key in items:
            continue
        total, active = stats.get(key, (0, 0))
        items[key] = {"id": None, "name": name, "total": total, "active": active}
    return sorted(items.values(), key=lambda item: item["name"].casefold())


async def categories_list(_: web.Request) -> web.Response:
    async with database.async_session() as session:
        items = await _category_items(session)
    return web.json_response({"items": items, "total": len(items)})


async def category_create(request: web.Request) -> web.Response:
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    try:
        name = _parse_name(body.get("name"))
    except ValueError as exc:
        return _err(str(exc))
    async with database.async_session() as session:
        await database.lock_key(session, "product-categories")
        duplicate = await session.scalar(
            select(ProductCategory.id).where(
                func.lower(ProductCategory.name) == name.casefold()
            )
        )
        if duplicate:
            return _err("Категория уже существует", 409)
        category = ProductCategory(name=name)
        session.add(category)
        await session.flush()
        item = {"id": category.id, "name": category.name, "total": 0, "active": 0}
    logger.info("product_category_created", category_id=item["id"], name=name)
    return web.json_response({"ok": True, "item": item}, status=201)


async def category_update(request: web.Request) -> web.Response:
    category_id = _int_id(request.match_info.get("category_id"))
    if not category_id:
        return _err("Категория не найдена", 404)
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    try:
        name = _parse_name(body.get("name"))
    except ValueError as exc:
        return _err(str(exc))
    async with database.async_session() as session:
        await database.lock_key(session, "product-categories")
        category = await session.scalar(
            select(ProductCategory)
            .where(ProductCategory.id == category_id)
            .with_for_update()
        )
        if category is None:
            return _err("Категория не найдена", 404)
        duplicate = await session.scalar(
            select(ProductCategory.id).where(
                func.lower(ProductCategory.name) == name.casefold(),
                ProductCategory.id != category_id,
            )
        )
        if duplicate:
            return _err("Категория уже существует", 409)
        old_name = category.name
        category.name = name
        await session.execute(
            update(Product)
            .where(func.lower(Product.category) == old_name.casefold())
            .values(category=name)
        )
        await session.flush()
        item = next(
            (
                category_item
                for category_item in await _category_items(session)
                if category_item["id"] == category_id
            ),
            {"id": category_id, "name": name, "total": 0, "active": 0},
        )
    logger.info(
        "product_category_renamed",
        category_id=category_id,
        old_name=old_name,
        name=name,
    )
    return web.json_response({"ok": True, "item": item})


async def category_delete(request: web.Request) -> web.Response:
    category_id = _int_id(request.match_info.get("category_id"))
    if not category_id:
        return _err("Категория не найдена", 404)
    async with database.async_session() as session:
        await database.lock_key(session, "product-categories")
        category = await session.scalar(
            select(ProductCategory)
            .where(ProductCategory.id == category_id)
            .with_for_update()
        )
        if category is None:
            return _err("Категория не найдена", 404)
        products_count = int(
            await session.scalar(
                select(func.count(Product.id)).where(
                    func.lower(Product.category) == category.name.casefold()
                )
            )
            or 0
        )
        if products_count:
            return _err(
                "В категории есть товары: сначала перенесите или удалите их",
                409,
            )
        name = category.name
        await session.execute(
            delete(ProductCategory).where(ProductCategory.id == category_id)
        )
    logger.info("product_category_deleted", category_id=category_id, name=name)
    return web.json_response({"ok": True, "message": "Категория удалена"})
