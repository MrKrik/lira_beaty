"""Профиль клиента, история записей и покупок."""

import time

from aiohttp import web

from .errors import err
from ...infrastructure.auth import verify_init_data
from ...infrastructure.database import db


async def api_profile(req):
    user = verify_init_data(req.query.get("initData", ""))
    if not user:
        return err("Откройте приложение из Telegram", 401)
    # Автоматически создаём карточку клиента при первом открытии профиля,
    # а при следующих входах обновляем актуальные данные Telegram.
    now = time.time()
    user_id = int(user["id"])
    existed = db.execute("select 1 from users where id=?", (user_id,)).fetchone() is not None
    db.execute(
        """insert into users(id, first_name, last_name, username, photo_url, created, updated)
           values(?,?,?,?,?,?,?)
           on conflict(id) do update set
             first_name=excluded.first_name,
             last_name=excluded.last_name,
             username=excluded.username,
             photo_url=excluded.photo_url,
             updated=excluded.updated""",
        (
            user_id,
            user.get("first_name", ""),
            user.get("last_name", ""),
            user.get("username", ""),
            user.get("photo_url", ""),
            now,
            now,
        ),
    )
    db.commit()
    saved_user = db.execute(
        "select id, first_name, last_name, username, photo_url, created from users where id=?",
        (user_id,),
    ).fetchone()
    rows = db.execute(
        "select b.id, b.day, b.time, b.price, b.status, b.promo, b.created, s.name "
        "from bookings b join services s on s.id=b.service_id "
        "where b.user_id=? order by b.day desc, b.time desc limit 20",
        (user_id,),
    ).fetchall()
    order_rows = db.execute(
        "select id, status, total, created from product_orders "
        "where user_id=? order by created desc limit 20",
        (user_id,),
    ).fetchall()
    orders = []
    for order in order_rows:
        items = db.execute(
            "select product_id, name, price, quantity from product_order_items "
            "where order_id=? order by id",
            (order["id"],),
        ).fetchall()
        orders.append({**dict(order), "items": [dict(item) for item in items]})
    return web.json_response(
        {
            "registered": True,
            "created_now": not existed,
            "user": dict(saved_user),
            "bookings": [dict(r) for r in rows],
            "orders": orders,
        }
    )
