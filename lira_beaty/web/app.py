"""HTTP API для Telegram Mini App."""

from pathlib import Path

from aiohttp import web

from .routes.catalog import (
    api_availability,
    api_categories,
    api_product_image,
    api_products,
    api_services,
    api_slots,
)
from .routes.checkout import api_book, api_promo, api_test_booking
from .routes.middleware import cors_middleware
from .routes.observability import observability_middleware, setup_observability_routes
from .routes.orders import api_test_purchase
from .routes.pages import index
from .routes.profile import api_profile
from ..admin import setup_admin_routes
from ..admin.auth import admin_auth_middleware


def create_app(bot, static_dir: Path) -> web.Application:
    """Собирает aiohttp-приложение: middleware, статику и маршруты API."""
    app = web.Application(
        middlewares=[
            observability_middleware,
            cors_middleware,
            admin_auth_middleware,
        ]
    )
    app["bot"] = bot

    async def config_local(_):
        path = static_dir / "config.local.js"
        if not path.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    app.add_routes(
        [
            web.get("/", index),
            web.get("/api/services", api_services),
            web.get("/api/products", api_products),
            web.get("/api/products/{product_id}/image", api_product_image),
            web.get("/api/categories", api_categories),
            web.get("/api/availability", api_availability),
            web.get("/api/slots", api_slots),
            web.get("/api/profile", api_profile),
            web.get("/config.js", lambda _: web.FileResponse(static_dir / "config.js")),
            web.get("/config.local.js", config_local),
            web.static("/static", static_dir),
            web.post("/api/promo", api_promo),
            web.post("/api/book", api_book),
            web.post("/api/test-booking", api_test_booking),
            web.post("/api/test-purchase", api_test_purchase),
        ]
    )
    setup_admin_routes(app)
    setup_observability_routes(app)
    return app
