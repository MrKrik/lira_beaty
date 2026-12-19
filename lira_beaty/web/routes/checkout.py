"""Проверка промокода и создание записи со счётом Telegram."""

import json
import logging
import time

from aiohttp import ContentTypeError, web
from aiogram.exceptions import TelegramAPIError
from aiogram.types import LabeledPrice

from .errors import err
from ...infrastructure.auth import verify_init_data
from ...domain.booking import amount, apply_promo, free_slots
from ...infrastructure.config import CURRENCY, PROVIDER_TOKEN, SALON
from ...infrastructure.database import db


def _save_booking(user, svc, day, tm, price, promo, status):
    cur = db.execute(
        "insert into bookings(user_id,user_name,service_id,day,time,price,promo,status,created) "
        "values(?,?,?,?,?,?,?,?,?)",
        (
            user["id"],
            user.get("first_name", ""),
            svc["id"],
            day,
            tm,
            price,
            promo,
            status,
            time.time(),
        ),
    )
    db.commit()
    return cur.lastrowid


async def api_promo(req):
    try:
        b = await req.json()
    except (json.JSONDecodeError, ContentTypeError):
        return err("Некорректный JSON")
    if not isinstance(b, dict):
        return err("Некорректный JSON")
    svc = db.execute(
        "select * from services where id=? and active=1", (b.get("service_id"),)
    ).fetchone()
    if not svc:
        return err("Услуга не найдена")
    price, code, e = apply_promo(b.get("code"), svc["price"])
    if e:
        return err(e)
    return web.json_response({"price": price, "code": code, "old_price": svc["price"]})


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
    svc = db.execute(
        "select * from services where id=? and active=1", (b.get("service_id"),)
    ).fetchone()
    if not svc:
        return err("Услуга не найдена")
    day, tm = b.get("date", ""), b.get("time", "")
    if tm not in free_slots(day, svc["duration"]):
        return err("Это время только что заняли. Выберите другое", 409)
    price, code, e = apply_promo(b.get("promo"), svc["price"])
    if e:
        return err(e)
    booking_id = _save_booking(user, svc, day, tm, price, code, "pending")
    try:
        link = await req.app["bot"].create_invoice_link(
            title=svc["name"],
            description=f"{day} в {tm} · {SALON}",
            payload=str(booking_id),
            provider_token=PROVIDER_TOKEN or None,
            currency=CURRENCY,
            prices=[LabeledPrice(label=svc["name"], amount=amount(price))],
        )
    except TelegramAPIError:
        db.execute("update bookings set status='cancelled' where id=?", (booking_id,))
        db.commit()
        logging.exception("Не удалось создать счёт Telegram для записи #%s", booking_id)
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
    svc = db.execute(
        "select * from services where id=? and active=1", (b.get("service_id"),)
    ).fetchone()
    if not svc:
        return err("Услуга не найдена")
    day, tm = b.get("date", ""), b.get("time", "")
    if tm not in free_slots(day, svc["duration"]):
        return err("Это время уже недоступно. Выберите другое", 409)

    booking_id = _save_booking(
        user, svc, day, tm, svc["price"], None, "test"
    )
    return web.json_response(
        {
            "booking_id": booking_id,
            "status": "test",
            "price": svc["price"],
        }
    )
