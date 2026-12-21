"""Авторизация в веб-админ-панели: пароль, подписанная cookie и лимит входов в Redis."""

import hashlib
import hmac
import time

from aiohttp import web

from ..infrastructure import state
from ..infrastructure.config import (
    ADMIN_PASSWORD,
    ADMIN_SECRET,
    ADMIN_SESSION_TTL,
    API_BASE_URL,
)
from ..infrastructure.state import StateUnavailable

COOKIE_NAME = "lira_admin"
MAX_FAILS = 10
FAIL_WINDOW = 600


def _signature(expires: int) -> str:
    return hmac.new(
        ADMIN_SECRET.encode(), str(expires).encode(), hashlib.sha256
    ).hexdigest()


def _make_cookie() -> str:
    expires = int(time.time()) + ADMIN_SESSION_TTL
    return f"{expires}.{_signature(expires)}"


def _cookie_valid(value: str | None) -> bool:
    if not value or "." not in value:
        return False
    raw_expires, signature = value.rsplit(".", 1)
    try:
        expires = int(raw_expires)
    except ValueError:
        return False
    return expires > time.time() and hmac.compare_digest(
        _signature(expires).encode(), signature.encode()
    )


def is_authenticated(request: web.Request) -> bool:
    return bool(ADMIN_PASSWORD) and _cookie_valid(
        request.cookies.get(COOKIE_NAME)
    )


async def _is_blocked(ip: str) -> bool:
    attempts = await state.get_state_store().login_failures(ip, FAIL_WINDOW)
    return attempts >= MAX_FAILS


def _state_unavailable(exc: Exception) -> web.Response:
    return web.json_response(
        {"error": f"Сервис входа временно недоступен. {exc}"}, status=503
    )


@web.middleware
async def admin_auth_middleware(request, handler):
    """Защищает все /admin/api/*, кроме входа."""
    path = request.path
    if not path.startswith("/admin/api/") or path == "/admin/api/login":
        return await handler(request)
    if not ADMIN_PASSWORD:
        return web.json_response(
            {"error": "Админ-панель отключена: задайте ADMIN_PASSWORD в .env"},
            status=503,
        )
    if not is_authenticated(request):
        return web.json_response(
            {"error": "Требуется вход в админ-панель"}, status=401
        )
    return await handler(request)


async def login(request: web.Request) -> web.Response:
    if not ADMIN_PASSWORD:
        return web.json_response(
            {"error": "Админ-панель отключена: задайте ADMIN_PASSWORD в .env"},
            status=503,
        )
    ip = request.remote or "?"
    try:
        blocked = await _is_blocked(ip)
    except StateUnavailable as exc:
        return _state_unavailable(exc)
    if blocked:
        return web.json_response(
            {"error": "Слишком много неудачных попыток. Повторите через 10 минут."},
            status=429,
        )
    try:
        body = await request.json()
    except Exception:
        body = {}
    password = body.get("password", "") if isinstance(body, dict) else ""
    if not isinstance(password, str) or not hmac.compare_digest(
        password.encode(), ADMIN_PASSWORD.encode()
    ):
        try:
            await state.get_state_store().record_login_failure(ip, FAIL_WINDOW)
        except StateUnavailable as exc:
            return _state_unavailable(exc)
        return web.json_response({"error": "Неверный пароль"}, status=401)

    try:
        await state.get_state_store().clear_login_failures(ip)
    except StateUnavailable as exc:
        return _state_unavailable(exc)
    response = web.json_response({"ok": True})
    response.set_cookie(
        COOKIE_NAME,
        _make_cookie(),
        max_age=ADMIN_SESSION_TTL,
        httponly=True,
        samesite="Lax",
        secure=API_BASE_URL.startswith("https"),
        path="/",
    )
    return response


async def logout(_: web.Request) -> web.Response:
    response = web.json_response({"ok": True})
    response.del_cookie(COOKIE_NAME, path="/")
    return response


async def session(_: web.Request) -> web.Response:
    return web.json_response({"ok": True, "admin": True})
