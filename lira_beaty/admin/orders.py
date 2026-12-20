"""Обзор статистики и работа с записями в админ-панели."""

import time
from datetime import date, timedelta

from aiohttp import web
from sqlalchemy import Text, cast, func, select

from ..infrastructure import database
from ..infrastructure.config import (
    API_BASE_URL,
    CLOSE_HOUR,
    CURRENCY,
    DAYS_AHEAD,
    HOLD_SECONDS,
    OPEN_HOUR,
    SALON,
    SYMBOL,
    WEBAPP_URL,
)
from ..infrastructure.database import DATABASE_LABEL
from ..infrastructure.models import Booking, Product, Promo, Service, User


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
    start = date.today() - timedelta(days=6)

    async with database.session_scope() as session:
        status_rows = (
            await session.execute(
                select(Booking.status, func.count().label("n"))
                .where(Booking.status != "test")
                .group_by(Booking.status)
            )
        ).all()
        by_status = {status: int(n) for status, n in status_rows}

        paid_revenue = int(
            await session.scalar(
                select(func.coalesce(func.sum(Booking.price), 0)).where(
                    Booking.status == "paid"
                )
            )
            or 0
        )
        today_row = (
            await session.execute(
                select(
                    func.count().label("n"),
                    func.coalesce(func.sum(Booking.price), 0).label("s"),
                ).where(Booking.status == "paid", Booking.day == today)
            )
        ).one()
        holds = int(
            await session.scalar(
                select(func.count()).where(
                    Booking.status == "pending", Booking.created > cutoff
                )
            )
            or 0
        )
        upcoming = int(
            await session.scalar(
                select(func.count()).where(
                    Booking.status == "paid", Booking.day >= today
                )
            )
            or 0
        )
        counts = {
            "services": int(
                await session.scalar(
                    select(func.count()).where(Service.active == 1)
                )
                or 0
            ),
            "products": int(
                await session.scalar(
                    select(func.count()).where(Product.active == 1)
                )
                or 0
            ),
            "users": int(
                await session.scalar(select(func.count()).select_from(User)) or 0
            ),
            "promos": int(
                await session.scalar(select(func.count()).select_from(Promo)) or 0
            ),
        }
        active_promos = int(
            await session.scalar(
                select(func.count()).where(Promo.active == 1)
            )
            or 0
        )
        rows = (
            await session.execute(
                select(
                    Booking.day,
                    func.count().label("n"),
                    func.coalesce(func.sum(Booking.price), 0).label("s"),
                )
                .where(Booking.status == "paid", Booking.day >= start.isoformat())
                .group_by(Booking.day)
            )
        ).all()

    per_day = {day: (int(n), int(s)) for day, n, s in rows}
    series = []
    for i in range(7):
        day = (start + timedelta(days=i)).isoformat()
        n, s = per_day.get(day, (0, 0))
        series.append({"day": day, "count": n, "revenue": s})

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
                "today": int(today_row.s or 0),
            },
            "today": {
                "paid": int(today_row.n or 0),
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
                # Ключ сохранён для совместимости с admin.html; значение — описание PostgreSQL.
                "db_path": DATABASE_LABEL,
            },
        }
    )


def _booking_filters(where: list, args: list, status: str, day: str, query: str):
    if status == "active":
        where.append(
            (Booking.status == "pending") & (Booking.created > time.time() - HOLD_SECONDS)
        )
    elif status in ("pending", "paid", "cancelled", "test"):
        where.append(Booking.status == status)

    if day:
        where.append(Booking.day == day)

    if query:
        like = f"%{query}%"
        where.append(
            (Booking.user_name.ilike(like))
            | (Service.name.ilike(like))
            | (func.coalesce(Booking.promo, "").ilike(like))
            | (cast(Booking.id, Text) == query)
        )


async def orders(request: web.Request) -> web.Response:
    status = request.query.get("status", "all")
    day = request.query.get("date", "").strip()
    query = request.query.get("q", "").strip()
    where: list = []
    _booking_filters(where, [], status, day, query)

    base = (
        select(
            Booking,
            Service.name.label("service_name"),
            Service.duration.label("duration"),
            User.username,
        )
        .select_from(Booking)
        .outerjoin(Service, Service.id == Booking.service_id)
        .outerjoin(User, User.id == Booking.user_id)
        .where(*where)
    )

    limit = _int_param(request.query.get("limit"), 50, 1, 200)
    offset = _int_param(request.query.get("offset"), 0, 0, 1_000_000)

    async with database.session_scope() as session:
        total = int(
            await session.scalar(
                select(func.count())
                .select_from(Booking)
                .outerjoin(Service, Service.id == Booking.service_id)
                .outerjoin(User, User.id == Booking.user_id)
                .where(*where)
            )
            or 0
        )
        rows = (
            await session.execute(
                base.order_by(
                    Booking.created.desc(), Booking.id.desc()
                ).limit(limit).offset(offset)
            )
        ).all()

    now = time.time()
    items = []
    for booking, service_name, duration, username in rows:
        item = {
            "id": booking.id,
            "user_id": booking.user_id,
            "user_name": booking.user_name,
            "day": booking.day,
            "time": booking.time,
            "price": booking.price,
            "status": booking.status,
            "promo": booking.promo,
            "created": booking.created,
            "charge_id": booking.charge_id,
            "service_name": service_name,
            "duration": duration,
            "username": username,
        }
        item["hold_active"] = (
            booking.status == "pending"
            and booking.created is not None
            and booking.created > now - HOLD_SECONDS
        )
        item["can_cancel"] = booking.status == "pending"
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
    query = (
        select(
            Booking.id,
            Booking.user_id,
            Booking.user_name,
            Booking.service_id,
            Booking.day,
            Booking.time,
            Booking.price,
            Booking.promo,
            Booking.status,
            Booking.created,
            Booking.charge_id,
            Service.name.label("service_name"),
            Service.duration.label("duration"),
            Service.price.label("service_price"),
            User.username.label("username"),
            User.first_name.label("first_name"),
            User.last_name.label("last_name"),
            User.photo_url.label("photo_url"),
        )
        .select_from(Booking)
        .outerjoin(Service, Service.id == Booking.service_id)
        .outerjoin(User, User.id == Booking.user_id)
        .where(Booking.id == booking_id)
    )
    async with database.session_scope() as session:
        row = (await session.execute(query)).mappings().first()
    if not row:
        return web.json_response({"error": "Запись не найдена"}, status=404)
    item = dict(row)
    item["hold_active"] = (
        row["status"] == "pending"
        and row["created"] is not None
        and row["created"] > time.time() - HOLD_SECONDS
    )
    item["can_cancel"] = row["status"] == "pending"
    item["expires_at"] = (row["created"] or 0) + HOLD_SECONDS
    return web.json_response(item)


async def cancel_order(request: web.Request) -> web.Response:
    booking_id = _int_param(
        request.match_info.get("booking_id"), 0, 0, 2_000_000_000
    )
    if not booking_id:
        return web.json_response({"error": "Некорректный номер записи"}, status=400)
    async with database.session_scope() as session:
        booking = await session.scalar(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        )
        if not booking:
            return web.json_response({"error": "Запись не найдена"}, status=404)
        if booking.status != "pending":
            return web.json_response(
                {
                    "error": "Отменить можно только запись, ожидающую оплаты. "
                    "Для оплаченной записи нужен возврат у платёжного провайдера."
                },
                status=409,
            )
        booking.status = "cancelled"
    return web.json_response(
        {"ok": True, "id": booking_id, "status": "cancelled"}
    )
