"""Календарь записей и редактирование бронирований в админ-панели."""

import re
import time
from datetime import date

from aiohttp import web

from ..infrastructure.config import CLOSE_HOUR, HOLD_SECONDS, OPEN_HOUR, SYMBOL
from ..infrastructure.database import db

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


def _booking_detail(booking_id: int) -> dict | None:
    row = db.execute(
        "select b.id, b.user_id, b.user_name, b.service_id, b.day, b.time, "
        "b.price, b.promo, b.status, b.created, b.charge_id, "
        "s.name service_name, s.duration, s.price service_price, u.username "
        "from bookings b "
        "left join services s on s.id=b.service_id "
        "left join users u on u.id=b.user_id "
        "where b.id=?",
        (booking_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["hold_active"] = (
        row["status"] == "pending"
        and row["created"] > time.time() - HOLD_SECONDS
    )
    return item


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

    rows = db.execute(
        "select b.id, b.user_id, b.user_name, b.service_id, b.day, b.time, "
        "b.price, b.promo, b.status, b.created, "
        "s.name service_name, coalesce(s.duration, 60) duration, u.username "
        "from bookings b "
        "left join services s on s.id=b.service_id "
        "left join users u on u.id=b.user_id "
        "where b.day>=? and b.day<? order by b.day, b.time, b.id",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    now = time.time()
    items = []
    for row in rows:
        item = dict(row)
        item["hold_active"] = (
            row["status"] == "pending"
            and row["created"] > now - HOLD_SECONDS
        )
        items.append(item)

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
    rows = db.execute(
        "select id, name, duration, price, category, active from services "
        "order by active desc, category collate nocase, id"
    ).fetchall()
    return web.json_response({"items": [dict(row) for row in rows]})


def _conflict(
    day: str,
    start_minutes: int,
    end_minutes: int,
    exclude_id: int | None,
    cutoff: float,
):
    """Ищет пересечение с оплаченной записью или активной бронью."""
    others = db.execute(
        "select b.id, b.time, coalesce(s.duration, 60) duration, "
        "s.name service_name "
        "from bookings b left join services s on s.id=b.service_id "
        "where b.day=? and b.id!=? and ("
        "b.status='paid' or (b.status='pending' and b.created>?)"
        ")",
        (day, exclude_id or 0, cutoff),
    ).fetchall()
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


def _validate_booking(body: dict, existing=None, exclude_id: int | None = None):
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
    service = db.execute(
        "select id, name, duration, price, active from services where id=?",
        (service_id,),
    ).fetchone()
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
        other = _conflict(
            day,
            start_minutes,
            start_minutes + duration,
            exclude_id,
            now - HOLD_SECONDS,
        )
        if other:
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
    data, error = _validate_booking(body)
    if error is not None:
        return error
    cursor = db.execute(
        "insert into bookings("
        "user_id, user_name, service_id, day, time, price, promo, status, created"
        ") values(null,?,?,?,?,?,null,?,?)",
        (
            data["user_name"],
            data["service_id"],
            data["day"],
            data["time"],
            data["price"],
            data["status"],
            data["created"],
        ),
    )
    db.commit()
    return web.json_response(
        {"ok": True, "item": _booking_detail(cursor.lastrowid)}, status=201
    )


async def booking_update(request: web.Request) -> web.Response:
    """Меняет услугу, дату, время, клиента, цену или статус записи."""
    booking_id = _int_id(request.match_info.get("booking_id"))
    if not booking_id:
        return _err("Некорректный номер записи")
    row = db.execute("select * from bookings where id=?", (booking_id,)).fetchone()
    if not row:
        return _err("Запись не найдена", 404)
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")

    data, error = _validate_booking(body, row, exclude_id=booking_id)
    if error is not None:
        return error

    db.execute(
        "update bookings set service_id=?, day=?, time=?, price=?, "
        "user_name=?, status=?, created=? where id=?",
        (
            data["service_id"],
            data["day"],
            data["time"],
            data["price"],
            data["user_name"],
            data["status"],
            data["created"],
            booking_id,
        ),
    )
    db.commit()
    return web.json_response({"ok": True, "item": _booking_detail(booking_id)})
