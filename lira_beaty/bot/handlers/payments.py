"""Оплата: pre-checkout и успешное платежное сообщение."""

import time

from aiogram import Bot, F, Router
from aiogram.types import Message, PreCheckoutQuery

from ...domain.booking import payment_allowed
from ...infrastructure.config import ADMINS, HOLD_SECONDS, SYMBOL
from ...infrastructure.database import db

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
    ok = bool(booking_id) and payment_allowed(booking_id)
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
    b = db.execute("select * from bookings where id=?", (bid,)).fetchone()
    if not b or b["status"] == "paid":
        return
    if b["status"] != "pending" or b["created"] < time.time() - HOLD_SECONDS:
        await m.answer("Время бронирования истекло. Оформите запись заново.")
        return
    collision = db.execute(
        "select 1 from bookings where day=? and time=? and status='paid' and id!=?",
        (b["day"], b["time"], b["id"]),
    ).fetchone()
    if collision:
        await m.answer(
            "Оплата получена, но это время уже занято другой записью. "
            "Свяжитесь с администратором для возврата."
        )
        return
    db.execute(
        "update bookings set status='paid', charge_id=? where id=?",
        (sp.telegram_payment_charge_id, bid),
    )
    if b["promo"]:
        db.execute("update promos set used=used+1 where code=?", (b["promo"],))
    db.commit()
    svc = db.execute("select name from services where id=?", (b["service_id"],)).fetchone()
    await m.answer(
        f"✅ Вы записаны!\n\n{svc['name']}\n📅 {b['day']} в {b['time']}\n"
        f"💳 Оплачено: {b['price']} {SYMBOL}"
    )
    for a in ADMINS:
        await bot.send_message(
            a,
            f"🆕 Новая запись #{bid}\n{svc['name']}\n{b['day']} {b['time']}\n"
            f"Клиент: {b['user_name']} (id {b['user_id']})\nСумма: {b['price']} {SYMBOL}"
            + (f"\nПромокод: {b['promo']}" if b["promo"] else ""),
        )
