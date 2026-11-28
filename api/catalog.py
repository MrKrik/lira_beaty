"""Каталог услуг и свободные слоты."""

from datetime import date, timedelta

from aiohttp import web

from api.errors import err
from booking import free_slots
from config import DAYS_AHEAD, SALON, SYMBOL
from database import db


async def api_services(_):
    rows = [dict(r) for r in db.execute("select * from services order by id")]
    return web.json_response(
        {"salon": SALON, "symbol": SYMBOL, "days": DAYS_AHEAD, "services": rows}
    )


async def api_products(_):
    rows = [
        dict(r)
        for r in db.execute(
            "select id, name, category as cat, price, old_price as old, emoji, "
            "description as desc, sale from products where active=1 order by id"
        )
    ]
    return web.json_response({"products": rows})


async def api_slots(req):
    duration = 60
    service_id = req.query.get("service_id")
    if service_id is not None:
        try:
            service_id = int(service_id)
        except ValueError:
            return err("Услуга не найдена")
        service = db.execute(
            "select duration from services where id=?", (service_id,)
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
        "select duration from services where id=?", (service_id,)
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
