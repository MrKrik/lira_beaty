"""CORS для запросов из браузера Mini App."""

from aiohttp import web

from ...infrastructure.config import CORS_ALLOWED_ORIGINS


@web.middleware
async def cors_middleware(request, handler):
    origin = request.headers.get("Origin", "")
    allowed = "*" in CORS_ALLOWED_ORIGINS or origin in CORS_ALLOWED_ORIGINS
    if request.method == "OPTIONS":
        response = web.Response(status=204)
    else:
        response = await handler(request)
    if origin and allowed:
        response.headers["Access-Control-Allow-Origin"] = (
            "*" if "*" in CORS_ALLOWED_ORIGINS else origin
        )
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Request-ID"
        response.headers["Access-Control-Expose-Headers"] = "X-Request-ID"
    return response
