"""Каталог услуг и товаров, категории и свободные слоты."""

from datetime import date, timedelta

from aiohttp import web
from sqlalchemy import select

from .errors import err
from ...domain.booking import free_slots
from ...infrastructure import database
from ...infrastructure.config import DAYS_AHEAD, SALON, SYMBOL
from ...infrastructure.models import Product, Service


def _categories(rows: list, key: str = "category") -> list[dict]:
    """Считает позиции по категориям для фильтров и группировки."""
    counts: dict[str, int] = {}
    for row in rows:
        name = (row[key] or "другое").strip() or "другое"
        counts[name] = counts.get(name, 0) + 1
    return [
        {"name": name, "count": counts[name]}
        for name in sorted(counts, key=str.casefold)
    ]


def _filter_category(rows: list, value: str | None, key: str = "category") -> list:
    if not value:
        return rows
    target = value.strip().casefold()
    return [row for row in rows if (row[key] or "другое").casefold() == target]


async def api_services(req):
    async with database.async_session() as session:
        result = await session.execute(
            select(
                Service.id,
                Service.name,
                Service.duration,
                Service.price,
                Service.category,
            )
            .where(Service.active == 1)
            .order_by(Service.category, Service.id)
        )
        rows = [dict(row) for row in result.mappings().all()]
    categories = _categories(rows)
    rows = _filter_category(rows, req.query.get("category"))
    return web.json_response(
        {
            "salon": SALON,
            "symbol": SYMBOL,
            "days": DAYS_AHEAD,
            "services": rows,
            "categories": categories,
        }
    )


async def api_products(req):
    async with database.async_session() as session:
        result = await session.execute(
            select(
                Product.id,
                Product.name,
                Product.category.label("cat"),
                Product.price,
                Product.old_price.label("old"),
                Product.emoji,
                Product.description.label("desc"),
                Product.sale,
            )
            .where(Product.active == 1)
            .order_by(Product.category, Product.id)
        )
        rows = [dict(row) for row in result.mappings().all()]
    categories = _categories(rows, key="cat")
    rows = _filter_category(rows, req.query.get("category"), key="cat")
    return web.json_response({"products": rows, "categories": categories})


async def api_categories(_):
    """Категории товаров и услуг с количеством активных позиций."""
    async with database.async_session() as session:
        product_rows = await session.execute(
            select(Product.category).where(Product.active == 1)
        )
        service_rows = await session.execute(
            select(Service.category).where(Service.active == 1)
        )
    products = _categories(
        [{"category": category} for category in product_rows.scalars()]
    )
    services = _categories(
        [{"category": category} for category in service_rows.scalars()]
    )
    return web.json_response({"products": products, "services": services})


async def api_slots(req):
    duration = 60
    service_id = req.query.get("service_id")
    async with database.async_session() as session:
        if service_id is not None:
            try:
                service_id = int(service_id)
            except ValueError:
                return err("Услуга не найдена")
            duration = await session.scalar(
                select(Service.duration).where(
                    Service.id == service_id, Service.active == 1
                )
            )
            if duration is None:
                return err("Услуга не найдена")
        slots = await free_slots(
            req.query.get("date", ""), duration, session=session
        )
    return web.json_response({"slots": slots})


async def api_availability(req):
    try:
        service_id = int(req.query.get("service_id", ""))
    except ValueError:
        return err("Услуга не найдена")
    async with database.async_session() as session:
        duration = await session.scalar(
            select(Service.duration).where(
                Service.id == service_id, Service.active == 1
            )
        )
        if duration is None:
            return err("Услуга не найдена")

        today = date.today()
        days = []
        for offset in range(DAYS_AHEAD + 1):
            day = (today + timedelta(days=offset)).isoformat()
            days.append(
                {
                    "date": day,
                    "available": bool(
                        await free_slots(day, duration, session=session)
                    ),
                }
            )
    return web.json_response({"days": days})
