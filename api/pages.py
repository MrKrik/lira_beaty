"""Раздача страницы Mini App."""

from pathlib import Path

from aiohttp import web


async def index(_):
    return web.FileResponse(Path(__file__).parent.parent / "static" / "index.html")
