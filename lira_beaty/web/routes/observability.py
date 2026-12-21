"""Наблюдаемость HTTP-слоя: /health, /metrics и middleware контекста запроса."""

from __future__ import annotations

import time

from aiohttp import web

from ...infrastructure import metrics
from ...infrastructure.auth import verify_init_data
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


async def health_check(request: web.Request) -> web.Response:
    """Публичный health-check: PostgreSQL, Redis и Ollama.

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
    """Добавляет /health и /metrics в приложение (без авторизации)."""
    app.router.add_get("/health", health_check)
    app.router.add_get("/metrics", metrics_view)


__all__ = [
    "health_check",
    "metrics_view",
    "observability_middleware",
    "setup_observability_routes",
]
