"""Услуги в админ-панели: создание, редактирование и удаление."""

from aiohttp import web
from sqlalchemy import func, select

from ..infrastructure import database
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.models import Booking, Service

logger = get_logger(__name__)

MAX_NAME = 200
MAX_CATEGORY = 100
MAX_PRICE = 100_000_000
MIN_DURATION = 5
MAX_DURATION = 1440
DEFAULT_DURATION = 60

_SERVICE_COLUMNS = (
    Service.id,
    Service.name,
    Service.duration,
    Service.price,
    Service.category,
    Service.active,
)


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


async def _service_row(session, service_id: int) -> dict | None:
    row = (
        await session.execute(
            select(*_SERVICE_COLUMNS).where(Service.id == service_id)
        )
    ).mappings().first()
    return dict(row) if row else None


def _parse_text(value, label: str, max_len: int, required: bool = False) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"{label}: ожидается строка")
    if required and not text:
        raise ValueError(f"{label}: обязательное поле")
    if len(text) > max_len:
        raise ValueError(f"{label}: не длиннее {max_len} символов")
    return text


def _parse_int(value, label: str, minimum: int, maximum: int) -> int:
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
    if number < minimum or number > maximum:
        raise ValueError(f"{label}: допустимо от {minimum} до {maximum}")
    return number


def _parse_active(value, default: int = 1) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in (0, 1):
        return value
    if isinstance(value, str) and value.strip().lower() in ("0", "1", "true", "false"):
        return 1 if value.strip().lower() in ("1", "true") else 0
    raise ValueError("Статус: ожидается 1 (в каталоге) или 0 (скрыта)")


def _validate_service(body: dict, existing: dict | None = None) -> dict:
    """Проверяет поля услуги. При existing обновляет только переданные ключи."""
    data: dict = {}
    if existing is None or "name" in body:
        data["name"] = _parse_text(
            body.get("name"), "Название", MAX_NAME, required=True
        )
    if existing is None or "category" in body:
        data["category"] = _parse_text(
            body.get("category"), "Категория", MAX_CATEGORY, required=True
        )
    if existing is None:
        raw_duration = body.get("duration")
        if raw_duration is None or (
            isinstance(raw_duration, str) and not raw_duration.strip()
        ):
            data["duration"] = DEFAULT_DURATION
        else:
            data["duration"] = _parse_int(
                raw_duration, "Длительность", MIN_DURATION, MAX_DURATION
            )
    elif "duration" in body:
        data["duration"] = _parse_int(
            body.get("duration"), "Длительность", MIN_DURATION, MAX_DURATION
        )
    if existing is None:
        raw_price = body.get("price")
        if raw_price is None or (
            isinstance(raw_price, str) and not raw_price.strip()
        ):
            data["price"] = 0
        else:
            data["price"] = _parse_int(raw_price, "Цена", 0, MAX_PRICE)
    elif "price" in body:
        data["price"] = _parse_int(body.get("price"), "Цена", 0, MAX_PRICE)
    if existing is None or "active" in body:
        data["active"] = _parse_active(body.get("active"), default=1)
    return data


async def service_create(request: web.Request) -> web.Response:
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    try:
        data = _validate_service(body)
    except ValueError as exc:
        return _err(str(exc))
    async with database.async_session() as session:
        service = Service(**data)
        session.add(service)
        await session.flush()
        item = await _service_row(session, service.id)
    logger.info("service_created", service_id=item["id"], name=item["name"])
    return web.json_response({"ok": True, "item": item}, status=201)


async def service_update(request: web.Request) -> web.Response:
    service_id = _int_id(request.match_info.get("service_id"))
    if not service_id:
        return _err("Услуга не найдена", 404)
    async with database.async_session() as session:
        existing = await _service_row(session, service_id)
        if not existing:
            return _err("Услуга не найдена", 404)
        body = await _json_body(request)
        if body is None:
            return _err("Некорректный JSON")
        try:
            data = _validate_service(body, existing)
        except ValueError as exc:
            return _err(str(exc))
        if data:
            service = await session.scalar(
                select(Service)
                .where(Service.id == service_id)
                .with_for_update()
            )
            if service is None:
                return _err("Услуга не найдена", 404)
            for key, value in data.items():
                setattr(service, key, value)
            await session.flush()
        item = await _service_row(session, service_id)
    logger.info("service_updated", service_id=service_id)
    return web.json_response({"ok": True, "item": item})


async def service_delete(request: web.Request) -> web.Response:
    service_id = _int_id(request.match_info.get("service_id"))
    if not service_id:
        return _err("Услуга не найдена", 404)
    async with database.async_session() as session:
        await database.lock_key(session, f"service:{service_id}")
        service = await session.scalar(
            select(Service).where(Service.id == service_id).with_for_update()
        )
        if service is None:
            return _err("Услуга не найдена", 404)
        bookings_count = int(
            await session.scalar(
                select(func.count(Booking.id)).where(
                    Booking.service_id == service_id
                )
            )
            or 0
        )
        if bookings_count:
            return _err(
                "По услуге есть записи: скройте её вместо удаления", 409
            )
        name = service.name
        await session.delete(service)
    logger.info("service_deleted", service_id=service_id, name=name)
    return web.json_response({"ok": True, "message": "Услуга удалена"})
