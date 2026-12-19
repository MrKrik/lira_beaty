"""Доменная логика записи: слоты, промокоды и суммы к оплате."""

import time
from datetime import date, datetime, timedelta

from ..infrastructure.config import CLOSE_HOUR, CURRENCY, DAYS_AHEAD, HOLD_SECONDS, OPEN_HOUR
from ..infrastructure.database import db


def amount(price: int) -> int:
    """Сумма в минимальных единицах валюты для Telegram Payments."""
    return price if CURRENCY == "XTR" else price * 100


def busy_intervals(
    day: str, exclude_booking_id: int | None = None
) -> list[tuple[int, int]]:
    cutoff = time.time() - HOLD_SECONDS
    query = (
        "select b.time, coalesce(s.duration, 60) as duration "
        "from bookings b left join services s on s.id=b.service_id "
        "where b.day=? and (b.status='paid' or (b.status='pending' and b.created>?))"
    )
    params = [day, cutoff]
    if exclude_booking_id is not None:
        query += " and b.id!=?"
        params.append(exclude_booking_id)
    rows = db.execute(query, params).fetchall()
    intervals = []
    for row in rows:
        start = datetime.strptime(row["time"], "%H:%M")
        start_minutes = start.hour * 60 + start.minute
        intervals.append((start_minutes, start_minutes + int(row["duration"] or 60)))
    return intervals


def _overlaps(start: int, duration: int, busy: list[tuple[int, int]]) -> bool:
    end = start + duration
    return any(start < busy_end and busy_start < end for busy_start, busy_end in busy)


def free_slots(
    day: str, duration: int = 60, exclude_booking_id: int | None = None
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
    busy, now = busy_intervals(day, exclude_booking_id), datetime.now()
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


def apply_promo(code: str | None, price: int):
    """→ (новая цена, код | None, ошибка | None)"""
    if not code or not code.strip():
        return price, None, None
    p = db.execute(
        "select * from promos where code=? and active=1", (code.strip().upper(),)
    ).fetchone()
    if not p:
        return price, None, "Такого промокода нет"
    if p["expires"] and p["expires"] < date.today().isoformat():
        return price, None, "Срок действия промокода истёк"
    if p["max_uses"] and p["used"] >= p["max_uses"]:
        return price, None, "Промокод уже использован максимальное число раз"
    off = price * p["value"] // 100 if p["kind"] == "percent" else p["value"]
    return max(price - off, 1), p["code"], None


def payment_allowed(booking_id: int) -> bool:
    """Повторная проверка записи перед подтверждением оплаты."""
    b = db.execute("select * from bookings where id=?", (booking_id,)).fetchone()
    if not b or b["status"] != "pending" or b["created"] < time.time() - HOLD_SECONDS:
        return False
    service = db.execute(
        "select duration from services where id=?", (b["service_id"],)
    ).fetchone()
    if not service:
        return False
    start = datetime.strptime(b["time"], "%H:%M")
    start_minutes = start.hour * 60 + start.minute
    if _overlaps(
        start_minutes,
        service["duration"],
        busy_intervals(b["day"], exclude_booking_id=b["id"]),
    ):
        return False
    if b["promo"]:
        p = db.execute("select * from promos where code=?", (b["promo"],)).fetchone()
        return bool(
            p
            and p["active"]
            and (not p["expires"] or p["expires"] >= date.today().isoformat())
            and (not p["max_uses"] or p["used"] < p["max_uses"])
        )
    return True
