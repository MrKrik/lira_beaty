"""Отдача страницы админ-панели."""

from pathlib import Path

from aiohttp import web

ADMIN_HTML = Path(__file__).parent / "admin.html"


async def admin_page(_: web.Request) -> web.Response:
    response = web.FileResponse(ADMIN_HTML)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
