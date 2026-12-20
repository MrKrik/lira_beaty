"""Доменная логика записи: слоты, промокоды и суммы к оплате."""

import time
from datetime import date, datetime, timedelta

from sqlalchemy import and_, func, or_, select

from ..infrastructure import database
from ..infrastructure.config import CLOSE_HOUR, CURRENCY, DAYS_AHEAD, HOLD_SECONDS, OPEN_HOUR
from ..infrastructure.models import Booking, Promo, Service


def amount(price: int) -> int:
    """Сумма в минимальных единицах валюты для Telegram Payments."""
    return price if CURRENCY == "XTR" else price * 100


async def busy_intervals(
    day: str,
    exclude_booking_id: int | None = None,
    *,
    session=None,
) -> list[tuple[int, int]]:
    """Интервалы занятости дня: оплаченные и неистёкшие pending-записи."""
    cutoff = time.time() - HOLD_SECONDS

    async def load(active_session):
        query = (
            select(
                Booking.time,
                func.coalesce(Service.duration, 60).label("duration"),
            )
            .select_from(Booking)
            .outerjoin(Service, Service.id == Booking.service_id)
            .where(Booking.day == day)
            .where(
                or_(
                    Booking.status == "paid",
                    and_(Booking.status == "pending", Booking.created > cutoff),
                )
            )
        )
        if exclude_booking_id is not None:
            query = query.where(Booking.id != exclude_booking_id)
        return (await active_session.execute(query)).all()

    if session is not None:
        rows = await load(session)
    else:
        async with database.session_scope() as own_session:
            rows = await load(own_session)

    intervals = []
    for booked_time, duration in rows:
        start = datetime.strptime(booked_time, "%H:%M")
        start_minutes = start.hour * 60 + start.minute
        intervals.append((start_minutes, start_minutes + int(duration or 60)))
    return intervals


def _overlaps(start: int, duration: int, busy: list[tuple[int, int]]) -> bool:
    end = start + duration
    return any(start < busy_end and busy_start < end for busy_start, busy_end in busy)


async def free_slots(
    day: str,
    duration: int = 60,
    exclude_booking_id: int | None = None,
    *,
    session=None,
) -> list[str]:
    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        return []
    if duration <= 0:
        return []
    today = date.today()
    if d < today or d > today + timedelta(days=DAYS_AHEAD):
        return []
    busy = await busy_intervals(
        day, exclude_booking_id=exclude_booking_id, session=session
    )
    now = datetime.now()
    out = []
    for h in range(OPEN_HOUR, CLOSE_HOUR):
        t = f"{h:02d}:00"
        start = h * 60
        end = start + duration
        if end > CLOSE_HOUR * 60 or (d == today and start <= now.hour * 60 + now.minute):
            continue
        if _overlaps(start, duration, busy):
            continue
        out.append(t)
    return out


async def apply_promo(code: str | None, price: int, *, session=None):
    """→ (новая цена, код | None, ошибка | None)"""
    if not code or not code.strip():
        return price, None, None

    async def load(active_session):
        return await active_session.scalar(
            select(Promo).where(Promo.code == code.strip().upper(), Promo.active == 1)
        )

    if session is not None:
        promo = await load(session)
    else:
        async with database.session_scope() as own_session:
            promo = await load(own_session)

    if not promo:
        return price, None, "Такого промокода нет"
    if promo.expires and promo.expires < date.today().isoformat():
        return price, None, "Срок действия промокода истёк"
    if promo.max_uses and promo.used >= promo.max_uses:
        return price, None, "Промокод уже использован максимальное число раз"
    off = price * promo.value // 100 if promo.kind == "percent" else promo.value
    return max(price - off, 1), promo.code, None


async def payment_allowed(booking_id: int, *, session=None) -> bool:
    """Повторная проверка записи перед подтверждением оплаты."""
    cutoff = time.time() - HOLD_SECONDS

    async def check(active_session):
        booking = await active_session.get(Booking, booking_id)
        if (
            not booking
            or booking.status != "pending"
            or booking.created < cutoff
        ):
            return False
        service = await active_session.get(Service, booking.service_id)
        if not service:
            return False
        start = datetime.strptime(booking.time, "%H:%M")
        start_minutes = start.hour * 60 + start.minute
        busy = await busy_intervals(
            booking.day,
            exclude_booking_id=booking.id,
            session=active_session,
        )
        if _overlaps(
            start_minutes,
            int(service.duration or 60),
            busy,
        ):
            return False
        if booking.promo:
            promo = await active_session.scalar(
                select(Promo).where(Promo.code == booking.promo)
            )
            return bool(
                promo
                and promo.active
                and (not promo.expires or promo.expires >= date.today().isoformat())
                and (not promo.max_uses or promo.used < promo.max_uses)
            )
        return True

    if session is not None:
        return await check(session)
    async with database.session_scope() as own_session:
        return await check(own_session)
