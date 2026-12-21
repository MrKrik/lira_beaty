"""Создание тестовых заказов на товары."""

import json
import time

from aiohttp import ContentTypeError, web
from sqlalchemy import select

from .errors import err
from ...infrastructure.auth import verify_init_data
from ...infrastructure import database
from ...infrastructure.logging_setup import bind_user_id, get_logger
from ...infrastructure.models import Product, ProductOrder, ProductOrderItem

logger = get_logger(__name__)


async def api_test_purchase(req):
    try:
        body = await req.json()
    except (json.JSONDecodeError, ContentTypeError):
        return err("Некорректный JSON")
    if not isinstance(body, dict):
        return err("Некорректный JSON")

    user = verify_init_data(body.get("initData", ""))
    if not user:
        return err("Откройте приложение из Telegram", 401)
    bind_user_id(user.get("id"))

    items = body.get("items")
    if not isinstance(items, list) or not items or len(items) > 20:
        return err("Корзина пуста или содержит слишком много товаров")

    quantities = {}
    for item in items:
        if not isinstance(item, dict):
            return err("Некорректный товар в корзине")
        product_id = item.get("product_id")
        quantity = item.get("quantity")
        if (
            type(product_id) is not int
            or product_id <= 0
            or type(quantity) is not int
            or not 1 <= quantity <= 99
        ):
            return err("Некорректное количество товара")
        quantities[product_id] = quantities.get(product_id, 0) + quantity
        if quantities[product_id] > 99:
            return err("Количество одного товара не может превышать 99")

    async with database.async_session() as session:
        order_items = []
        total = 0
        for product_id, quantity in quantities.items():
            product = await session.scalar(
                select(Product).where(
                    Product.id == product_id, Product.active == 1
                )
            )
            if not product:
                return err("Товар не найден")
            price = int(product.price)
            total += price * quantity
            order_items.append(
                (product_id, product.name, price, quantity)
            )

        order = ProductOrder(
            user_id=int(user["id"]),
            status="test",
            total=total,
            created=time.time(),
        )
        session.add(order)
        await session.flush()
        order_id = order.id
        session.add_all(
            [
                ProductOrderItem(
                    order_id=order_id,
                    product_id=product_id,
                    name=name,
                    price=price,
                    quantity=quantity,
                )
                for product_id, name, price, quantity in order_items
            ]
        )

    logger.info(
        "product_order_created",
        order_id=order_id,
        status="test",
        total=total,
        items_count=len(order_items),
    )
    return web.json_response(
        {"order_id": order_id, "status": "test", "total": total}
    )
