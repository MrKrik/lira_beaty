"""Наблюдаемость HTTP-слоя: публичный /health, служебные /metrics и /health.

Публичные приложения (Mini App API на PORT и админ-панель на ADMIN_PORT)
отдают только лёгкий ``GET /health`` — ответ ``{"status": "ok"}`` без
обращений к PostgreSQL, Redis и Ollama. ``/metrics`` на них не регистрируется
(404), а детальный отчёт о зависимостях доступен только на отдельном
служебном сервере ``create_observability_app()`` (METRICS_HOST:METRICS_PORT,
по умолчанию 127.0.0.1:9090).

Если задан OBSERVABILITY_TOKEN, оба маршрута служебного приложения требуют
заголовок ``Authorization: Bearer <токен>``.
"""

from __future__ import annotations

import hmac
import time

from aiohttp import web

from ...infrastructure import metrics
from ...infrastructure.auth import verify_init_data
from ...infrastructure.config import OBSERVABILITY_TOKEN
from ...infrastructure.healthchecks import (
    build_health_report,
    refresh_dependency_metrics,
)
from ...infrastructure.logging_setup import (
    bind_request_context,
    bind_user_id,
    clear_request_context,
    current_user_id,
    get_logger,
)

logger = get_logger(__name__)


def _route_label(request: web.Request) -> str:
    """Шаблон маршрута для метрик (без конкретных id и query-параметров)."""
    try:
        route = request.match_info.route
        resource = getattr(route, "resource", None)
        canonical = getattr(resource, "canonical", None)
    except Exception:
        canonical = None
    return canonical or "unmatched"


@web.middleware
async def observability_middleware(request: web.Request, handler):
    """Единый контекст request_id/user_id, метрики и access-лог запроса."""
    started = time.perf_counter()
    request_id = bind_request_context(request.headers.get("X-Request-ID"))
    method = request.method
    metrics.HTTP_REQUESTS_IN_PROGRESS.labels(method=method).inc()
    status = 500
    try:
        # Для GET-запросов (например, /api/profile?initData=...) проверяем
        # подпись initData и сразу привязываем user_id к контексту логов.
        # В POST-обработчиках это делает bind_user_id после verify_init_data.
        if current_user_id() is None:
            try:
                init_data = request.query.get("initData")
            except Exception:
                init_data = None
            if init_data:
                user = verify_init_data(init_data)
                if user:
                    bind_user_id(user.get("id"))
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            status = exc.status
            exc.headers["X-Request-ID"] = request_id
            raise
        except Exception:
            status = 500
            logger.exception(
                "http_request_failed", method=method, path=request.path
            )
            response = web.Response(
                status=500,
                text="500 Internal Server Error\n\nServer got itself in trouble",
                content_type="text/plain",
                charset="utf-8",
            )
        status = response.status
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        duration = time.perf_counter() - started
        route = _route_label(request)
        metrics.observe_http_request(method, route, status, duration)
        metrics.HTTP_REQUESTS_IN_PROGRESS.labels(method=method).dec()
        log = (
            logger.error
            if status >= 500
            else logger.warning
            if status >= 400
            else logger.info
        )
        log(
            "http_request",
            method=method,
            route=route,
            path=request.path,
            status=status,
            duration_ms=round(duration * 1000, 2),
            client_ip=request.remote,
        )
        clear_request_context()


def _bearer_matches(header: str, expected: str) -> bool:
    """Сравнивает ``Authorization: Bearer <токен>`` за постоянное время."""
    parts = (header or "").strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    provided = parts[1].strip().encode("utf-8", "surrogateescape")
    return hmac.compare_digest(provided, expected.encode("utf-8"))


@web.middleware
async def observability_auth_middleware(request: web.Request, handler):
    """Проверяет Bearer-токен служебного приложения, если он настроен."""
    expected = request.app.get("observability_token", "")
    if not expected:
        return await handler(request)
    if _bearer_matches(request.headers.get("Authorization", ""), expected):
        return await handler(request)
    logger.warning(
        "observability_auth_failed",
        method=request.method,
        path=request.path,
        client_ip=request.remote,
    )
    return web.json_response(
        {"error": "Требуется заголовок Authorization: Bearer <токен>"},
        status=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def liveness_check(request: web.Request) -> web.Response:
    """Лёгкий публичный health-check: живость процесса без опроса зависимостей."""
    return web.json_response(
        {"status": "ok"},
        headers={"Cache-Control": "no-store"},
    )


async def health_check(request: web.Request) -> web.Response:
    """Полный health-check служебного сервера: PostgreSQL, Redis и Ollama.

    HTTP 200 для ok/degraded, 503 — если недоступна обязательная зависимость
    (PostgreSQL или настроенный Redis). Ollama необязательна: без неё
    приложение работает в режиме degraded.
    """
    checks, status = await refresh_dependency_metrics()
    report = build_health_report(checks, status)
    if status == "unhealthy":
        logger.error("health_check_unhealthy", checks=checks)
    elif status == "degraded":
        logger.warning("health_check_degraded", checks=checks)
    else:
        logger.debug("health_check_ok", checks=checks)
    return web.json_response(
        report,
        status=200 if report["ok"] else 503,
        headers={"Cache-Control": "no-store"},
    )


async def metrics_view(_: web.Request) -> web.Response:
    """Эндпоинт Prometheus: обновляет gauges зависимостей и отдаёт метрики."""
    try:
        await refresh_dependency_metrics()
    except Exception:
        logger.exception("metrics_dependency_refresh_failed")
    return web.Response(
        body=metrics.render_latest(),
        headers={
            "Content-Type": metrics.CONTENT_TYPE_LATEST,
            "Cache-Control": "no-store",
        },
    )


def setup_observability_routes(app: web.Application) -> None:
    """Публичное приложение: только лёгкий GET /health, без /metrics."""
    app.router.add_get("/health", liveness_check)


def create_observability_app(token: str | None = None) -> web.Application:
    """Служебное приложение: Prometheus GET /metrics и детальный GET /health.

    ``token=None`` берёт OBSERVABILITY_TOKEN из .env; пустая строка отключает
    проверку Authorization (безопасно только на loopback METRICS_HOST).
    """
    expected = (OBSERVABILITY_TOKEN if token is None else token).strip()
    app = web.Application(
        middlewares=[observability_middleware, observability_auth_middleware]
    )
    app["observability_token"] = expected
    app.router.add_get("/metrics", metrics_view)
    app.router.add_get("/health", health_check)
    return app


async def start_observability_server(
    host: str, port: int, *, token: str | None = None
) -> web.AppRunner | None:
    """Поднимает служебный сервер в текущем event loop; port <= 0 отключает его."""
    if not port or port <= 0:
        return None
    app = create_observability_app(token=token)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
    except Exception:
        await runner.cleanup()
        raise
    logger.info(
        "observability_server_started",
        host=host,
        port=port,
        auth=bool(app["observability_token"]),
    )
    return runner


async def stop_observability_server(runner: web.AppRunner | None) -> None:
    """Останавливает служебный сервер (если он запускался)."""
    if runner is None:
        return
    await runner.cleanup()
    logger.info("observability_server_stopped")


__all__ = [
    "create_observability_app",
    "health_check",
    "liveness_check",
    "metrics_view",
    "observability_auth_middleware",
    "observability_middleware",
    "setup_observability_routes",
    "start_observability_server",
    "stop_observability_server",
]
