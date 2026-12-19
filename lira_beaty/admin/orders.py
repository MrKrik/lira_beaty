"""Обзор статистики и работа с записями в админ-панели."""

import time
from datetime import date, timedelta

from aiohttp import web

from ..infrastructure.config import (
    API_BASE_URL,
    CLOSE_HOUR,
    CURRENCY,
    DAYS_AHEAD,
    DB_PATH,
    HOLD_SECONDS,
    OPEN_HOUR,
    SALON,
    SYMBOL,
    WEBAPP_URL,
)
from ..infrastructure.database import db

BASE_QUERY = (
    "from bookings b "
    "left join services s on s.id=b.service_id "
    "left join users u on u.id=b.user_id"
)


def _int_param(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


async def overview(_: web.Request) -> web.Response:
    now = time.time()
    cutoff = now - HOLD_SECONDS
    today = date.today().isoformat()

    by_status = {
        r["status"]: r["n"]
        for r in db.execute(
            "select status, count(*) n from bookings "
            "where status!='test' group by status"
        ).fetchall()
    }
    paid_revenue = db.execute(
        "select coalesce(sum(price),0) from bookings where status='paid'"
    ).fetchone()[0]
    today_row = db.execute(
        "select count(*) n, coalesce(sum(price),0) s from bookings "
        "where status='paid' and day=?",
        (today,),
    ).fetchone()
    holds = db.execute(
        "select count(*) from bookings where status='pending' and created>?",
        (cutoff,),
    ).fetchone()[0]
    upcoming = db.execute(
        "select count(*) from bookings where status='paid' and day>=?",
        (today,),
    ).fetchone()[0]
    counts = {
        "services": db.execute(
            "select count(*) from services where active=1"
        ).fetchone()[0],
        "products": db.execute(
            "select count(*) from products where active=1"
        ).fetchone()[0],
        "users": db.execute("select count(*) from users").fetchone()[0],
        "promos": db.execute("select count(*) from promos").fetchone()[0],
    }
    active_promos = db.execute(
        "select count(*) from promos where active=1"
    ).fetchone()[0]

    start = date.today() - timedelta(days=6)
    rows = db.execute(
        "select day, count(*) n, coalesce(sum(price),0) s from bookings "
        "where status='paid' and day>=? group by day",
        (start.isoformat(),),
    ).fetchall()
    per_day = {r["day"]: r for r in rows}
    series = []
    for i in range(7):
        day = (start + timedelta(days=i)).isoformat()
        row = per_day.get(day)
        series.append(
            {
                "day": day,
                "count": row["n"] if row else 0,
                "revenue": row["s"] if row else 0,
            }
        )

    return web.json_response(
        {
            "bookings": {
                "total": sum(by_status.values()),
                "paid": by_status.get("paid", 0),
                "pending": by_status.get("pending", 0),
                "cancelled": by_status.get("cancelled", 0),
            },
            "revenue": {
                "total": paid_revenue,
                "today": today_row["s"],
            },
            "today": {
                "paid": today_row["n"],
                "upcoming": upcoming,
            },
            "active_holds": holds,
            "counts": {
                "services": counts["services"],
                "products": counts["products"],
                "users": counts["users"],
                "promos": counts["promos"],
                "active_promos": active_promos,
            },
            "series": series,
            "config": {
                "salon": SALON,
                "symbol": SYMBOL,
                "currency": CURRENCY,
                "payment_mode": "Telegram Stars"
                if CURRENCY == "XTR"
                else "Платёжный провайдер",
                "webapp_url": WEBAPP_URL,
                "api_base": API_BASE_URL,
                "admin_url": f"{API_BASE_URL}/admin",
                "open_hour": OPEN_HOUR,
                "close_hour": CLOSE_HOUR,
                "days_ahead": DAYS_AHEAD,
                "hold_seconds": HOLD_SECONDS,
                "db_path": DB_PATH,
            },
        }
    )


async def orders(request: web.Request) -> web.Response:
    status = request.query.get("status", "all")
    where, args = [], []
    if status == "active":
        where.append("b.status='pending' and b.created>?")
        args.append(time.time() - HOLD_SECONDS)
    elif status in ("pending", "paid", "cancelled", "test"):
        where.append("b.status=?")
        args.append(status)

    day = request.query.get("date", "").strip()
    if day:
        where.append("b.day=?")
        args.append(day)

    query = request.query.get("q", "").strip()
    if query:
        like = f"%{query}%"
        where.append(
            "(b.user_name like ? or s.name like ? or coalesce(b.promo,'') like ? "
            "or cast(b.id as text)=?)"
        )
        args += [like, like, like, query]

    clause = (" where " + " and ".join(where)) if where else ""
    total = db.execute(
        "select count(*) " + BASE_QUERY + clause, args
    ).fetchone()[0]

    limit = _int_param(request.query.get("limit"), 50, 1, 200)
    offset = _int_param(request.query.get("offset"), 0, 0, 1_000_000)
    rows = db.execute(
        "select b.id, b.user_id, b.user_name, b.day, b.time, b.price, "
        "b.status, b.promo, b.created, b.charge_id, "
        "s.name service_name, s.duration, u.username "
        + BASE_QUERY
        + clause
        + " order by b.created desc limit ? offset ?",
        args + [limit, offset],
    ).fetchall()

    now = time.time()
    items = []
    for row in rows:
        item = dict(row)
        item["hold_active"] = (
            row["status"] == "pending" and row["created"] > now - HOLD_SECONDS
        )
        item["can_cancel"] = row["status"] == "pending"
        items.append(item)

    return web.json_response(
        {
            "total": total,
            "limit": limit,
            "offset": offset,
            "now": now,
            "items": items,
        }
    )


async def order_detail(request: web.Request) -> web.Response:
    booking_id = _int_param(
        request.match_info.get("booking_id"), 0, 0, 2_000_000_000
    )
    if not booking_id:
        return web.json_response({"error": "Некорректный номер записи"}, status=400)
    row = db.execute(
        "select b.id, b.user_id, b.user_name, b.service_id, b.day, b.time, "
        "b.price, b.promo, b.status, b.created, b.charge_id, "
        "s.name service_name, s.duration, s.price service_price, "
        "u.username, u.first_name, u.last_name, u.photo_url "
        + BASE_QUERY
        + " where b.id=?",
        (booking_id,),
    ).fetchone()
    if not row:
        return web.json_response({"error": "Запись не найдена"}, status=404)
    item = dict(row)
    item["hold_active"] = (
        row["status"] == "pending"
        and row["created"] > time.time() - HOLD_SECONDS
    )
    item["can_cancel"] = row["status"] == "pending"
    item["expires_at"] = row["created"] + HOLD_SECONDS
    return web.json_response(item)


async def cancel_order(request: web.Request) -> web.Response:
    booking_id = _int_param(
        request.match_info.get("booking_id"), 0, 0, 2_000_000_000
    )
    if not booking_id:
        return web.json_response({"error": "Некорректный номер записи"}, status=400)
    row = db.execute(
        "select id, status from bookings where id=?", (booking_id,)
    ).fetchone()
    if not row:
        return web.json_response({"error": "Запись не найдена"}, status=404)
    if row["status"] != "pending":
        return web.json_response(
            {
                "error": "Отменить можно только запись, ожидающую оплаты. "
                "Для оплаченной записи нужен возврат у платёжного провайдера."
            },
            status=409,
        )
    db.execute(
        "update bookings set status='cancelled' where id=? and status='pending'",
        (booking_id,),
    )
    db.commit()
    return web.json_response({"ok": True, "id": booking_id, "status": "cancelled"})
