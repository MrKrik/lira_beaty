"""Веб-админ-панель: заказы и проверка работоспособности."""

from aiohttp import web

from admin_panel.ai import ai_cancel, ai_confirm, ai_parse
from admin_panel.auth import admin_auth_middleware, login, logout, session
from admin_panel.calendar import (
    booking_create,
    booking_update,
    calendar_list,
    services_list,
)
from admin_panel.health import health, invoice_check
from admin_panel.orders import cancel_order, order_detail, orders, overview
from admin_panel.pages import admin_page
from admin_panel.products import product_create, product_update, products_list


def setup_admin_routes(app: web.Application) -> None:
    app.add_routes(
        [
            web.get("/admin", admin_page),
            web.post("/admin/api/login", login),
            web.post("/admin/api/logout", logout),
            web.get("/admin/api/session", session),
            web.get("/admin/api/overview", overview),
            web.get("/admin/api/orders", orders),
            web.post("/admin/api/orders", booking_create),
            web.get("/admin/api/orders/{booking_id}", order_detail),
            web.put("/admin/api/orders/{booking_id}", booking_update),
            web.post("/admin/api/orders/{booking_id}/cancel", cancel_order),
            web.get("/admin/api/calendar", calendar_list),
            web.get("/admin/api/services", services_list),
            web.get("/admin/api/products", products_list),
            web.post("/admin/api/products", product_create),
            web.put("/admin/api/products/{product_id}", product_update),
            web.get("/admin/api/health", health),
            web.post("/admin/api/health/invoice", invoice_check),
            web.post("/admin/api/ai/parse", ai_parse),
            web.post("/admin/api/ai/confirm", ai_confirm),
            web.post("/admin/api/ai/cancel", ai_cancel),
        ]
    )


def create_admin_app(bot=None) -> web.Application:
    """Отдельное приложение только с админ-панелью (без Mini App API и polling).

    bot нужен только для проверок Telegram и тестового счёта; без него панель
    работает, а эти действия возвращают понятную ошибку.
    """
    app = web.Application(middlewares=[admin_auth_middleware])
    app["bot"] = bot
    setup_admin_routes(app)
    return app
