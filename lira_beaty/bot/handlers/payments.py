"""Оплата: pre-checkout и успешное платежное сообщение."""

import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.types import Message, PreCheckoutQuery
from sqlalchemy import func, select, update

from ...domain.booking import busy_intervals, payment_allowed
from ...infrastructure import database
from ...infrastructure.config import ADMINS, HOLD_SECONDS, SYMBOL
from ...infrastructure.logging_setup import get_logger
from ...infrastructure.models import Booking, Promo, Service

logger = get_logger(__name__)
router = Router()


def _booking_id(payload: str) -> int | None:
    """Тестовые счета админ-панели имеют payload вида healthcheck-…"""
    try:
        return int(payload)
    except (TypeError, ValueError):
        return None


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    if q.invoice_payload.startswith("healthcheck-"):
        return await q.answer(ok=True)
    booking_id = _booking_id(q.invoice_payload)
    ok = bool(booking_id) and await payment_allowed(booking_id)
    await q.answer(
        ok=ok,
        error_message=None
        if ok
        else "Время или промокод больше недоступны. Оформите запись заново.",
    )


@router.message(F.successful_payment)
async def paid(m: Message, bot: Bot):
    sp = m.successful_payment
    bid = _booking_id(sp.invoice_payload)
    if bid is None:
        await m.answer(
            "✅ Тестовый платёж получен. Счёт и оплата работают, запись не создавалась."
        )
        return

    expired = False
    collision = False
    booking = None
    service_name = None
    async with database.async_session() as session:
        # Сериализуем подтверждение оплаты с бронированием того же дня.
        day = await session.scalar(select(Booking.day).where(Booking.id == bid))
        if day is not None:
            await database.lock_day(session, day)
        booking = await session.scalar(
            select(Booking).where(Booking.id == bid).with_for_update()
        )
        if not booking or booking.status == "paid":
            return
        if booking.status != "pending" or booking.created < time.time() - HOLD_SECONDS:
            expired = True
        else:
            # Повторно проверяем пересечение с уже оплаченными записями:
            # между pre-checkout и successful_payment слот мог занять другой клиент.
            try:
                start = datetime.strptime(booking.time, "%H:%M")
                start_minutes = start.hour * 60 + start.minute
            except (TypeError, ValueError):
                start_minutes = None
            if start_minutes is not None:
                duration = int(
                    await session.scalar(
                        select(func.coalesce(Service.duration, 60)).where(
                            Service.id == booking.service_id
                        )
                    )
                    or 60
                )
                end_minutes = start_minutes + max(duration, 1)
                busy = await busy_intervals(
                    booking.day,
                    exclude_booking_id=booking.id,
                    session=session,
                )
                collision = any(
                    start_minutes < busy_end and busy_start < end_minutes
                    for busy_start, busy_end in busy
                )
            if not collision:
                booking.status = "paid"
                booking.charge_id = sp.telegram_payment_charge_id
                if booking.promo:
                    await session.execute(
                        update(Promo)
                        .where(Promo.code == booking.promo)
                        .values(used=func.coalesce(Promo.used, 0) + 1)
                    )
                service_name = await session.scalar(
                    select(Service.name).where(Service.id == booking.service_id)
                )

    if expired:
        logger.warning("booking_payment_expired", booking_id=bid)
        await m.answer("Время бронирования истекло. Оформите запись заново.")
        return
    if collision or booking is None:
        logger.warning("booking_payment_collision", booking_id=bid)
        await m.answer(
            "Оплата получена, но это время уже занято другой записью. "
            "Свяжитесь с администратором для возврата."
        )
        return

    logger.info(
        "booking_paid",
        booking_id=bid,
        service_id=booking.service_id,
        price=booking.price,
        day=booking.day,
        time=booking.time,
    )
    await m.answer(
        f"✅ Вы записаны!\n\n{service_name}\n📅 {booking.day} в {booking.time}\n"
        f"💳 Оплачено: {booking.price} {SYMBOL}"
    )
    for a in ADMINS:
        await bot.send_message(
            a,
            f"🆕 Новая запись #{bid}\n{service_name}\n{booking.day} {booking.time}\n"
            f"Клиент: {booking.user_name} (id {booking.user_id})\nСумма: {booking.price} {SYMBOL}"
            + (f"\nПромокод: {booking.promo}" if booking.promo else ""),
        )
