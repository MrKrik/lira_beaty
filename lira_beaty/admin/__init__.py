"""Веб-админ-панель: заказы, товары, календарь записей и проверка работоспособности."""

from aiohttp import web

from .ai import ai_cancel, ai_confirm, ai_parse
from .auth import admin_auth_middleware, login, logout, session
from .calendar import (
    booking_create,
    booking_update,
    calendar_list,
    services_list,
)
from .categories import (
    categories_list,
    category_create,
    category_delete,
    category_update,
)
from .health import health, invoice_check
from .orders import cancel_order, order_detail, orders, overview
from .pages import admin_page
from .products import (
    product_create,
    product_image,
    product_image_delete,
    product_image_placeholder,
    product_image_upload,
    product_update,
    products_list,
)
from .services import service_create, service_delete, service_update
from ..web.routes.observability import (
    observability_middleware,
    setup_observability_routes,
)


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
            web.get("/admin/api/products", products_list),
            web.post("/admin/api/products", product_create),
            web.get("/admin/api/categories", categories_list),
            web.post("/admin/api/categories", category_create),
            web.put("/admin/api/categories/{category_id}", category_update),
            web.delete("/admin/api/categories/{category_id}", category_delete),
            web.get(
                "/admin/api/product-placeholder.jpg", product_image_placeholder
            ),
            web.get("/admin/api/products/{product_id}/image", product_image),
            web.post("/admin/api/products/{product_id}/image", product_image_upload),
            web.delete(
                "/admin/api/products/{product_id}/image", product_image_delete
            ),
            web.put("/admin/api/products/{product_id}", product_update),
            web.get("/admin/api/calendar", calendar_list),
            web.get("/admin/api/services", services_list),
            web.post("/admin/api/services", service_create),
            web.put("/admin/api/services/{service_id}", service_update),
            web.delete("/admin/api/services/{service_id}", service_delete),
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
    app = web.Application(
        middlewares=[observability_middleware, admin_auth_middleware]
    )
    app["bot"] = bot
    setup_admin_routes(app)
    setup_observability_routes(app)
    return app
