"""Каталог услуг и товаров, категории и свободные слоты."""

from datetime import date, timedelta

from aiohttp import web

from .errors import err
from ...domain.booking import free_slots
from ...infrastructure.config import DAYS_AHEAD, SALON, SYMBOL
from ...infrastructure.database import db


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
    rows = [
        dict(r)
        for r in db.execute(
            "select id, name, duration, price, category from services "
            "where active=1 order by category, id"
        )
    ]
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
    rows = [
        dict(r)
        for r in db.execute(
            "select id, name, category as cat, price, old_price as old, emoji, "
            "description as desc, sale from products where active=1 "
            "order by category, id"
        )
    ]
    categories = _categories(rows, key="cat")
    rows = _filter_category(rows, req.query.get("category"), key="cat")
    return web.json_response({"products": rows, "categories": categories})


async def api_categories(_):
    """Категории товаров и услуг с количеством активных позиций."""
    products = _categories(
        [dict(r) for r in db.execute("select category from products where active=1")]
    )
    services = _categories(
        [dict(r) for r in db.execute("select category from services where active=1")]
    )
    return web.json_response({"products": products, "services": services})


async def api_slots(req):
    duration = 60
    service_id = req.query.get("service_id")
    if service_id is not None:
        try:
            service_id = int(service_id)
        except ValueError:
            return err("Услуга не найдена")
        service = db.execute(
            "select duration from services where id=? and active=1", (service_id,)
        ).fetchone()
        if not service:
            return err("Услуга не найдена")
        duration = service["duration"]
    return web.json_response(
        {"slots": free_slots(req.query.get("date", ""), duration)}
    )


async def api_availability(req):
    try:
        service_id = int(req.query.get("service_id", ""))
    except ValueError:
        return err("Услуга не найдена")
    service = db.execute(
        "select duration from services where id=? and active=1", (service_id,)
    ).fetchone()
    if not service:
        return err("Услуга не найдена")

    today = date.today()
    days = []
    for offset in range(DAYS_AHEAD + 1):
        day = (today + timedelta(days=offset)).isoformat()
        days.append(
            {
                "date": day,
                "available": bool(free_slots(day, service["duration"])),
            }
        )
    return web.json_response({"days": days})
