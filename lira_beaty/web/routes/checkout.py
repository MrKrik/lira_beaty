"""Проверка промокода и создание записи со счётом Telegram."""

import json
import time

from aiohttp import ContentTypeError, web
from aiogram.exceptions import TelegramAPIError
from aiogram.types import LabeledPrice
from sqlalchemy import select, update

from .errors import err
from ...infrastructure.auth import verify_init_data
from ...domain.booking import amount, apply_promo, free_slots
from ...infrastructure import database
from ...infrastructure.config import CURRENCY, PROVIDER_TOKEN, SALON
from ...infrastructure.logging_setup import bind_user_id, get_logger
from ...infrastructure.models import Booking, Service

logger = get_logger(__name__)


async def _save_booking(session, user, svc, day, tm, price, promo, status):
    booking = Booking(
        user_id=user["id"],
        user_name=user.get("first_name", ""),
        service_id=svc.id,
        day=day,
        time=tm,
        price=price,
        promo=promo,
        status=status,
        created=time.time(),
    )
    session.add(booking)
    await session.flush()
    return booking.id


async def api_promo(req):
    try:
        b = await req.json()
    except (json.JSONDecodeError, ContentTypeError):
        return err("Некорректный JSON")
    if not isinstance(b, dict):
        return err("Некорректный JSON")
    async with database.async_session() as session:
        svc = await session.scalar(
            select(Service).where(
                Service.id == b.get("service_id"), Service.active == 1
            )
        )
        if not svc:
            return err("Услуга не найдена")
        price, code, e = await apply_promo(
            b.get("code"), svc.price, session=session
        )
    if e:
        return err(e)
    return web.json_response({"price": price, "code": code, "old_price": svc.price})


async def api_book(req):
    try:
        b = await req.json()
    except (json.JSONDecodeError, ContentTypeError):
        return err("Некорректный JSON")
    if not isinstance(b, dict):
        return err("Некорректный JSON")
    user = verify_init_data(b.get("initData", ""))
    if not user:
        return err("Откройте приложение из Telegram", 401)
    bind_user_id(user.get("id"))

    day, tm = b.get("date", ""), b.get("time", "")
    async with database.async_session() as session:
        # Блокировка дня сериализует проверку слота и вставку записи,
        # чтобы две одновременные брони не заняли одно время.
        await database.lock_day(session, day if isinstance(day, str) else None)
        svc = await session.scalar(
            select(Service).where(
                Service.id == b.get("service_id"), Service.active == 1
            )
        )
        if not svc:
            return err("Услуга не найдена")
        if tm not in await free_slots(day, svc.duration, session=session):
            return err("Это время только что заняли. Выберите другое", 409)
        price, code, e = await apply_promo(
            b.get("promo"), svc.price, session=session
        )
        if e:
            return err(e)
        booking_id = await _save_booking(
            session, user, svc, day, tm, price, code, "pending"
        )
        service_name = svc.name
        service_id = svc.id

    logger.info(
        "booking_created",
        booking_id=booking_id,
        service_id=service_id,
        day=day,
        time=tm,
        price=price,
        status="pending",
        promo=code,
    )
    try:
        link = await req.app["bot"].create_invoice_link(
            title=service_name,
            description=f"{day} в {tm} · {SALON}",
            payload=str(booking_id),
            provider_token=PROVIDER_TOKEN or None,
            currency=CURRENCY,
            prices=[LabeledPrice(label=service_name, amount=amount(price))],
        )
    except TelegramAPIError as exc:
        async with database.async_session() as session:
            await session.execute(
                update(Booking)
                .where(Booking.id == booking_id)
                .values(status="cancelled")
            )
        logger.exception(
            "telegram_invoice_failed", booking_id=booking_id, error=str(exc)
        )
        return err("Не удалось создать счёт в Telegram", 502)
    return web.json_response({"link": link})


async def api_test_booking(req):
    try:
        b = await req.json()
    except (json.JSONDecodeError, ContentTypeError):
        return err("Некорректный JSON")
    if not isinstance(b, dict):
        return err("Некорректный JSON")
    user = verify_init_data(b.get("initData", ""))
    if not user:
        return err("Откройте приложение из Telegram", 401)
    bind_user_id(user.get("id"))

    day, tm = b.get("date", ""), b.get("time", "")
    async with database.async_session() as session:
        await database.lock_day(session, day if isinstance(day, str) else None)
        svc = await session.scalar(
            select(Service).where(
                Service.id == b.get("service_id"), Service.active == 1
            )
        )
        if not svc:
            return err("Услуга не найдена")
        if tm not in await free_slots(day, svc.duration, session=session):
            return err("Это время уже недоступно. Выберите другое", 409)
        booking_id = await _save_booking(
            session, user, svc, day, tm, svc.price, None, "test"
        )
        price = svc.price
        service_id = svc.id

    logger.info(
        "booking_created",
        booking_id=booking_id,
        service_id=service_id,
        day=day,
        time=tm,
        price=price,
        status="test",
    )
    return web.json_response(
        {
            "booking_id": booking_id,
            "status": "test",
            "price": price,
        }
    )
