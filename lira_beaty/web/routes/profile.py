"""Профиль клиента, история записей и покупок."""

import time

from aiohttp import web
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .errors import err
from ...infrastructure.auth import verify_init_data
from ...infrastructure import database
from ...infrastructure.logging_setup import bind_user_id
from ...infrastructure.models import (
    Booking,
    ProductOrder,
    ProductOrderItem,
    Service,
    User,
)


async def api_profile(req):
    user = verify_init_data(req.query.get("initData", ""))
    if not user:
        return err("Откройте приложение из Telegram", 401)
    bind_user_id(user.get("id"))
    # Автоматически создаём карточку клиента при первом открытии профиля,
    # а при следующих входах обновляем актуальные данные Telegram.
    now = time.time()
    user_id = int(user["id"])
    values = {
        "id": user_id,
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "username": user.get("username", ""),
        "photo_url": user.get("photo_url", ""),
        "created": now,
        "updated": now,
    }
    async with database.async_session() as session:
        existed = await session.get(User, user_id) is not None
        upsert = pg_insert(User).values(**values)
        await session.execute(
            upsert.on_conflict_do_update(
                index_elements=[User.id],
                set_={
                    "first_name": upsert.excluded.first_name,
                    "last_name": upsert.excluded.last_name,
                    "username": upsert.excluded.username,
                    "photo_url": upsert.excluded.photo_url,
                    "updated": upsert.excluded.updated,
                },
            )
        )
        saved_user = (
            await session.execute(
                select(
                    User.id,
                    User.first_name,
                    User.last_name,
                    User.username,
                    User.photo_url,
                    User.created,
                ).where(User.id == user_id)
            )
        ).mappings().one()
        rows = (
            await session.execute(
                select(
                    Booking.id,
                    Booking.day,
                    Booking.time,
                    Booking.price,
                    Booking.status,
                    Booking.promo,
                    Booking.created,
                    Service.name,
                )
                .select_from(Booking)
                .join(Service, Service.id == Booking.service_id)
                .where(Booking.user_id == user_id)
                .order_by(Booking.day.desc(), Booking.time.desc())
                .limit(20)
            )
        ).mappings().all()
        order_rows = (
            await session.execute(
                select(
                    ProductOrder.id,
                    ProductOrder.status,
                    ProductOrder.total,
                    ProductOrder.created,
                )
                .where(ProductOrder.user_id == user_id)
                .order_by(ProductOrder.created.desc())
                .limit(20)
            )
        ).mappings().all()
        orders = []
        for order in order_rows:
            items = (
                await session.execute(
                    select(
                        ProductOrderItem.product_id,
                        ProductOrderItem.name,
                        ProductOrderItem.price,
                        ProductOrderItem.quantity,
                    )
                    .where(ProductOrderItem.order_id == order["id"])
                    .order_by(ProductOrderItem.id)
                )
            ).mappings().all()
            orders.append(
                {**dict(order), "items": [dict(item) for item in items]}
            )

    return web.json_response(
        {
            "registered": True,
            "created_now": not existed,
            "user": dict(saved_user),
            "bookings": [dict(r) for r in rows],
            "orders": orders,
        }
    )
