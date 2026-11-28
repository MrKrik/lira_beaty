"""Веб-админ-панель: заказы и проверка работоспособности."""

from aiohttp import web

from admin_panel.ai import ai_cancel, ai_confirm, ai_parse
from admin_panel.auth import login, logout, session
from admin_panel.health import health, invoice_check
from admin_panel.orders import cancel_order, order_detail, orders, overview
from admin_panel.pages import admin_page


def setup_admin_routes(app: web.Application) -> None:
    app.add_routes(
        [
            web.get("/admin", admin_page),
            web.post("/admin/api/login", login),
            web.post("/admin/api/logout", logout),
            web.get("/admin/api/session", session),
            web.get("/admin/api/overview", overview),
            web.get("/admin/api/orders", orders),
            web.get("/admin/api/orders/{booking_id}", order_detail),
            web.post("/admin/api/orders/{booking_id}/cancel", cancel_order),
            web.get("/admin/api/health", health),
            web.post("/admin/api/health/invoice", invoice_check),
            web.post("/admin/api/ai/parse", ai_parse),
            web.post("/admin/api/ai/confirm", ai_confirm),
            web.post("/admin/api/ai/cancel", ai_cancel),
        ]
    )
