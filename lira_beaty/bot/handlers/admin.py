"""Административные команды бота."""

from datetime import date

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ...admin.health import collect_health
from ...infrastructure import database
from ...infrastructure.config import ADMIN_PASSWORD, API_BASE_URL, SYMBOL
from ...infrastructure.models import Booking, Promo, Service
from .filters import admin_only

router = Router()


@router.message(Command("addpromo"), admin_only)
async def add_promo(m: Message):
    # /addpromo SUMMER percent 15 100 2026-12-31   (лимит и дата необязательны; лимит 0 = без лимита)
    a = (m.text or "").split()[1:]
    if len(a) < 3 or a[1] not in ("percent", "fixed") or not a[2].isdigit():
        return await m.answer(
            "Формат: /addpromo КОД percent|fixed ЗНАЧЕНИЕ [ЛИМИТ] [ГГГГ-ММ-ДД]\n"
            "Пример: /addpromo SUMMER percent 15 100 2026-12-31"
        )
    value = int(a[2])
    if value <= 0 or (a[1] == "percent" and value > 100):
        return await m.answer(
            "Значение промокода должно быть больше 0; процент не может превышать 100"
        )
    if len(a) > 4:
        try:
            date.fromisoformat(a[4])
        except ValueError:
            return await m.answer("Дата должна быть в формате ГГГГ-ММ-ДД")
    values = {
        "code": a[0].upper(),
        "kind": a[1],
        "value": int(a[2]),
        "max_uses": int(a[3]) if len(a) > 3 and a[3].isdigit() else 0,
        "used": 0,
        "expires": a[4] if len(a) > 4 else None,
        "active": 1,
    }
    async with database.async_session() as session:
        upsert = pg_insert(Promo).values(**values)
        await session.execute(
            upsert.on_conflict_do_update(
                index_elements=[Promo.code],
                set_={
                    "kind": upsert.excluded.kind,
                    "value": upsert.excluded.value,
                    "max_uses": upsert.excluded.max_uses,
                    "used": 0,
                    "expires": upsert.excluded.expires,
                    "active": 1,
                },
            )
        )
    await m.answer(f"Промокод {a[0].upper()} сохранён")


@router.message(Command("delpromo"), admin_only)
async def del_promo(m: Message):
    a = (m.text or "").split()[1:]
    if a:
        async with database.async_session() as session:
            await session.execute(
                update(Promo).where(Promo.code == a[0].upper()).values(active=0)
            )
        await m.answer(f"Промокод {a[0].upper()} отключён")


@router.message(Command("promos"), admin_only)
async def list_promos(m: Message):
    async with database.async_session() as session:
        rows = (
            await session.execute(
                select(
                    Promo.code,
                    Promo.kind,
                    Promo.value,
                    Promo.max_uses,
                    Promo.used,
                    Promo.expires,
                )
                .where(Promo.active == 1)
                .order_by(Promo.code)
            )
        ).mappings().all()
    await m.answer(
        "\n".join(
            f"{r['code']}: -{r['value']}{'%' if r['kind'] == 'percent' else ' ' + SYMBOL}, "
            f"использован {r['used']}/{r['max_uses'] or '∞'}, до {r['expires'] or '—'}"
            for r in rows
        )
        or "Промокодов нет"
    )


@router.message(Command("bookings"), admin_only)
async def list_bookings(m: Message):
    async with database.async_session() as session:
        rows = (
            await session.execute(
                select(
                    Booking.day,
                    Booking.time,
                    Booking.user_name,
                    Service.name,
                )
                .select_from(Booking)
                .join(Service, Service.id == Booking.service_id)
                .where(Booking.status == "paid", Booking.day >= date.today().isoformat())
                .order_by(Booking.day, Booking.time)
            )
        ).mappings().all()
    await m.answer(
        "\n".join(
            f"{r['day']} {r['time']} — {r['name']} — {r['user_name']}" for r in rows
        )
        or "Записей нет"
    )


@router.message(Command("addservice"), admin_only)
async def add_service(m: Message):
    # /addservice 60 2500 Название услуги [--cat=категория]
    tokens = (m.text or "").split()[1:]
    category = "другое"
    args = []
    for token in tokens:
        if token.startswith("--cat="):
            category = token[len("--cat="):].strip().replace("_", " ") or "другое"
        else:
            args.append(token)
    if len(args) < 3 or not (args[0].isdigit() and args[1].isdigit()):
        return await m.answer(
            "Формат: /addservice МИНУТЫ ЦЕНА Название [--cat=категория]\n"
            "Пример: /addservice 90 2800 Маникюр --cat=ногти"
        )
    name = " ".join(args[2:])
    category = category.lower()
    async with database.async_session() as session:
        session.add(
            Service(
                name=name,
                duration=int(args[0]),
                price=int(args[1]),
                category=category,
                active=1,
            )
        )
    await m.answer(f"Услуга «{name}» добавлена в категорию «{category}»")


@router.message(Command("admin"), admin_only)
async def admin_link(m: Message):
    if not ADMIN_PASSWORD:
        return await m.answer(
            "Админ-панель отключена: задайте ADMIN_PASSWORD в .env и перезапустите бота."
        )
    url = f"{API_BASE_URL}/admin"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Открыть админ-панель", url=url)]]
    )
    await m.answer(f"Админ-панель: {url}", reply_markup=kb)


@router.message(Command("health"), admin_only)
async def health_command(m: Message, bot: Bot):
    report = await collect_health(bot)
    lines = [
        f"{'✅' if c['ok'] else '❌'} {c['title']}: {c['detail']}"
        for c in report["checks"]
    ]
    lines.append("")
    lines.append(
        "Итог: всё в порядке"
        if report["ok"]
        else "Итог: есть проблемы — проверьте детали"
    )
    await m.answer("\n".join(lines))
