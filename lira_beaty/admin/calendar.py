"""Календарь записей и редактирование бронирований в админ-панели."""

import re
import time
from datetime import date

from aiohttp import web
from sqlalchemy import and_, func, or_, select

from ..infrastructure import database
from ..infrastructure.config import CLOSE_HOUR, HOLD_SECONDS, OPEN_HOUR, SYMBOL
from ..infrastructure.models import Booking, Service, User

STATUSES = ("pending", "paid", "cancelled", "test")
MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
MAX_PRICE = 100_000_000
MAX_NAME = 200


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


def _parse_int(value, label: str, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label}: ожидается целое число")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip():
        try:
            number = int(value.strip())
        except ValueError:
            raise ValueError(f"{label}: ожидается целое число") from None
    else:
        raise ValueError(f"{label}: ожидается целое число")
    if number < minimum or number > MAX_PRICE:
        raise ValueError(f"{label}: допустимо от {minimum} до {MAX_PRICE}")
    return number


def _parse_time(raw) -> tuple[str, int]:
    """→ (HH:MM, минуты от начала суток) или ValueError."""
    if not isinstance(raw, str):
        raise ValueError("Время: ожидается строка ЧЧ:ММ")
    match = TIME_RE.match(raw.strip())
    if not match:
        raise ValueError("Время: ожидается формат ЧЧ:ММ")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Время: некорректные часы или минуты")
    return f"{hour:02d}:{minute:02d}", hour * 60 + minute


def _time_minutes(raw) -> int | None:
    try:
        _, minutes = _parse_time(raw)
    except ValueError:
        return None
    return minutes


_BOOKING_COLUMNS = (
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
)


def _booking_select():
    return (
        select(*_BOOKING_COLUMNS)
        .select_from(Booking)
        .outerjoin(Service, Service.id == Booking.service_id)
        .outerjoin(User, User.id == Booking.user_id)
    )


def _booking_dict(row) -> dict:
    item = dict(row)
    created = item.get("created")
    item["hold_active"] = bool(
        item.get("status") == "pending"
        and created is not None
        and created > time.time() - HOLD_SECONDS
    )
    return item


async def _booking_detail(session, booking_id: int) -> dict | None:
    row = (
        await session.execute(_booking_select().where(Booking.id == booking_id))
    ).mappings().first()
    return _booking_dict(row) if row else None


async def calendar_list(request: web.Request) -> web.Response:
    """Записи за месяц (month=ГГГГ-ММ, по умолчанию текущий)."""
    today = date.today()
    month = request.query.get("month", "").strip() or f"{today:%Y-%m}"
    match = MONTH_RE.match(month)
    if not match:
        return _err("Месяц должен быть в формате ГГГГ-ММ")
    year, month_number = int(match.group(1)), int(match.group(2))
    if not (1 <= month_number <= 12) or not (2000 <= year <= 2100):
        return _err("Некорректный месяц")
    start = date(year, month_number, 1)
    end = date(
        year + (month_number == 12),
        1 if month_number == 12 else month_number + 1,
        1,
    )

    async with database.async_session() as session:
        rows = (
            await session.execute(
                _booking_select()
                .where(Booking.day >= start.isoformat(), Booking.day < end.isoformat())
                .order_by(Booking.day, Booking.time, Booking.id)
            )
        ).mappings().all()

    items = [_booking_dict(row) for row in rows]
    return web.json_response(
        {
            "month": month,
            "today": today.isoformat(),
            "items": items,
            "meta": {
                "open_hour": OPEN_HOUR,
                "close_hour": CLOSE_HOUR,
                "symbol": SYMBOL,
            },
        }
    )


async def services_list(_: web.Request) -> web.Response:
    async with database.async_session() as session:
        rows = (
            await session.execute(
                select(
                    Service.id,
                    Service.name,
                    Service.duration,
                    Service.price,
                    Service.category,
                    Service.active,
                ).order_by(
                    Service.active.desc(),
                    func.lower(Service.category),
                    Service.id,
                )
            )
        ).mappings().all()
    return web.json_response({"items": [dict(row) for row in rows]})


async def _conflict(
    session,
    day: str,
    start_minutes: int,
    end_minutes: int,
    exclude_id: int | None,
    cutoff: float,
):
    """Ищет пересечение с оплаченной записью или активной бронью."""
    query = (
        select(
            Booking.id,
            Booking.time,
            func.coalesce(Service.duration, 60).label("duration"),
            Service.name.label("service_name"),
        )
        .select_from(Booking)
        .outerjoin(Service, Service.id == Booking.service_id)
        .where(Booking.day == day)
        .where(Booking.id != (exclude_id or 0))
        .where(
            or_(
                Booking.status == "paid",
                and_(Booking.status == "pending", Booking.created > cutoff),
            )
        )
    )
    others = (await session.execute(query)).mappings().all()
    for other in others:
        other_start = _time_minutes(other["time"])
        if other_start is None:
            continue
        other_end = other_start + max(int(other["duration"] or 60), 1)
        if start_minutes < other_end and other_start < end_minutes:
            return other
    return None


def _conflict_error(other) -> web.Response:
    return _err(
        f"Время пересекается с записью #{other['id']} "
        f"({other['time']}, {other['service_name'] or 'услуга'})",
        409,
    )


async def _validate_booking(
    session, body: dict, existing=None, exclude_id: int | None = None
):
    """Проверяет поля новой или существующей записи.

    → (данные, None) либо (None, ответ с ошибкой).
    При existing отсутствующие в body поля берутся из записи.
    """
    # Услуга
    if "service_id" in body:
        try:
            service_id = _parse_int(body.get("service_id"), "Услуга")
        except ValueError as exc:
            return None, _err(str(exc))
    elif existing is None:
        return None, _err("Услуга: обязательное поле")
    else:
        service_id = existing["service_id"]
    service = (
        await session.execute(
            select(
                Service.id,
                Service.name,
                Service.duration,
                Service.price,
                Service.active,
            ).where(Service.id == service_id)
        )
    ).mappings().first()
    if not service:
        return None, _err("Услуга не найдена")
    if existing is None:
        if not service["active"]:
            return None, _err("Услуга скрыта из каталога и недоступна для новых записей")
    elif service_id != existing["service_id"] and not service["active"]:
        return None, _err("Услуга скрыта из каталога и недоступна для новых записей")
    duration = max(int(service["duration"] or 60), 1)

    # Дата
    if "day" in body:
        raw_day = body.get("day")
    elif existing is None:
        return None, _err("Дата: обязательное поле")
    else:
        raw_day = existing["day"]
    if not isinstance(raw_day, str):
        return None, _err("Дата: ожидается строка ГГГГ-ММ-ДД")
    try:
        day = date.fromisoformat(raw_day.strip()).isoformat()
    except ValueError:
        return None, _err("Дата: ожидается формат ГГГГ-ММ-ДД")

    # Время и рабочие часы
    if "time" in body:
        raw_time = body.get("time")
    elif existing is None:
        return None, _err("Время: обязательное поле")
    else:
        raw_time = existing["time"]
    try:
        time_text, start_minutes = _parse_time(raw_time)
    except ValueError as exc:
        return None, _err(str(exc))
    if start_minutes < OPEN_HOUR * 60:
        return None, _err(f"Время раньше открытия ({OPEN_HOUR:02d}:00)")
    if start_minutes + duration > CLOSE_HOUR * 60:
        return None, _err(
            f"Услуга не помещается в рабочие часы (до {CLOSE_HOUR:02d}:00)"
        )

    # Клиент
    if "user_name" in body:
        raw_name = body.get("user_name")
    elif existing is None:
        raw_name = ""
    else:
        raw_name = existing["user_name"] or ""
    if raw_name is None:
        raw_name = ""
    if not isinstance(raw_name, str):
        return None, _err("Клиент: ожидается строка")
    user_name = raw_name.strip()
    if len(user_name) > MAX_NAME:
        return None, _err(f"Клиент: не длиннее {MAX_NAME} символов")

    # Цена: для новой записи без цены берём прайс услуги.
    raw_price = body.get("price")
    price_missing = "price" not in body or raw_price is None or (
        isinstance(raw_price, str) and not raw_price.strip()
    )
    if existing is None and price_missing:
        price = max(int(service["price"] or 0), 0)
    elif "price" in body:
        try:
            price = _parse_int(raw_price, "Стоимость")
        except ValueError as exc:
            return None, _err(str(exc))
    else:
        price = existing["price"]

    # Статус: новая запись по умолчанию считается оплаченной и занимает слот.
    if existing is None and "status" not in body:
        status = "paid"
    else:
        status = body.get("status", existing["status"] if existing else None)
    if not isinstance(status, str) or status not in STATUSES:
        return None, _err("Некорректный статус записи")

    now = time.time()
    # Сохранение записи в ожидании оплаты обновляет срок удержания слота.
    if status == "pending":
        created = now
    else:
        created = existing["created"] if existing is not None else now

    # Проверка пересечений с другими активными записями.
    if status in ("paid", "pending"):
        other = await _conflict(
            session,
            day,
            start_minutes,
            start_minutes + duration,
            exclude_id,
            now - HOLD_SECONDS,
        )
        if other is not None:
            return None, _conflict_error(other)

    return (
        {
            "service_id": service_id,
            "day": day,
            "time": time_text,
            "price": price,
            "user_name": user_name,
            "status": status,
            "created": created,
        },
        None,
    )


async def booking_create(request: web.Request) -> web.Response:
    """Создаёт запись вручную из календаря админ-панели."""
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    raw_day = body.get("day")
    async with database.async_session() as session:
        await database.lock_day(
            session, raw_day.strip() if isinstance(raw_day, str) else None
        )
        data, error = await _validate_booking(session, body)
        if error is not None:
            return error
        booking = Booking(
            user_id=None,
            user_name=data["user_name"],
            service_id=data["service_id"],
            day=data["day"],
            time=data["time"],
            price=data["price"],
            promo=None,
            status=data["status"],
            created=data["created"],
        )
        session.add(booking)
        await session.flush()
        item = await _booking_detail(session, booking.id)
    return web.json_response({"ok": True, "item": item}, status=201)


async def booking_update(request: web.Request) -> web.Response:
    """Меняет услугу, дату, время, клиента, цену или статус записи."""
    booking_id = _int_id(request.match_info.get("booking_id"))
    if not booking_id:
        return _err("Некорректный номер записи")
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")

    async with database.async_session() as session:
        current = await session.get(Booking, booking_id)
        if not current:
            return _err("Запись не найдена", 404)
        raw_day = body.get("day") if "day" in body else current.day
        target_day = raw_day.strip() if isinstance(raw_day, str) else None
        # Блокируем старую и новую дату, затем перечитываем запись FOR UPDATE.
        await database.lock_day(session, current.day, target_day)
        locked = await session.scalar(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        )
        if not locked:
            return _err("Запись не найдена", 404)
        existing = {
            "id": locked.id,
            "service_id": locked.service_id,
            "day": locked.day,
            "time": locked.time,
            "price": locked.price,
            "user_name": locked.user_name,
            "status": locked.status,
            "created": locked.created,
        }
        data, error = await _validate_booking(
            session, body, existing, exclude_id=booking_id
        )
        if error is not None:
            return error
        for key, value in data.items():
            setattr(locked, key, value)
        await session.flush()
        item = await _booking_detail(session, booking_id)
    return web.json_response({"ok": True, "item": item})
