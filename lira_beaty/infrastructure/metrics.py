"""Метрики Prometheus для HTTP-слоя, AI-ассистента и зависимостей.

Метрики регистрируются в стандартном реестре prometheus_client: вместе с
ними ``/metrics`` отдаёт стандартные process_* / python_* метрики процесса.
Имена прикладных метрик начинаются с ``lira_``.
"""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

HTTP_REQUESTS_TOTAL = Counter(
    "lira_http_requests_total",
    "Количество HTTP-запросов",
    ["method", "route", "status"],
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "lira_http_request_duration_seconds",
    "Длительность обработки HTTP-запросов, секунды",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)
HTTP_REQUESTS_IN_PROGRESS = Gauge(
    "lira_http_requests_in_progress",
    "HTTP-запросы, обрабатываемые прямо сейчас",
    ["method"],
)

AI_PARSE_TOTAL = Counter(
    "lira_ai_parse_total",
    "Результаты разбора AI-команд моделью",
    ["result"],
)
AI_PARSE_DURATION_SECONDS = Histogram(
    "lira_ai_parse_duration_seconds",
    "Длительность разбора AI-команды, секунды",
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0, 120.0),
)
AI_APPLY_TOTAL = Counter(
    "lira_ai_apply_total",
    "Результаты применения подтверждённых AI-команд",
    ["action", "ok"],
)

ADMIN_LOGIN_TOTAL = Counter(
    "lira_admin_login_total",
    "Попытки входа в веб-админ-панель",
    ["result"],
)

DEPENDENCY_UP = Gauge(
    "lira_dependency_up",
    "Доступность зависимости: 1 — доступна, 0 — нет",
    ["dependency"],
)
DEPENDENCY_CHECK_DURATION_SECONDS = Histogram(
    "lira_dependency_check_duration_seconds",
    "Длительность проверки доступности зависимости, секунды",
    ["dependency"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
HEALTH_STATUS = Gauge(
    "lira_health_status",
    "Итоговый статус /health: 1 — ok, 0.5 — degraded, 0 — unhealthy",
)


def observe_http_request(method: str, route: str, status: int | str, seconds: float) -> None:
    HTTP_REQUESTS_TOTAL.labels(
        method=method, route=route, status=str(status)
    ).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=method, route=route).observe(
        max(0.0, seconds)
    )


def observe_ai_parse(ok: bool, seconds: float) -> None:
    AI_PARSE_TOTAL.labels(result="ok" if ok else "error").inc()
    AI_PARSE_DURATION_SECONDS.observe(max(0.0, seconds))


def observe_ai_apply(action: str, ok: bool) -> None:
    AI_APPLY_TOTAL.labels(
        action=action or "unknown", ok="true" if ok else "false"
    ).inc()


def observe_admin_login(result: str) -> None:
    ADMIN_LOGIN_TOTAL.labels(result=result).inc()


def render_latest() -> bytes:
    return generate_latest()


__all__ = [
    "ADMIN_LOGIN_TOTAL",
    "AI_APPLY_TOTAL",
    "AI_PARSE_DURATION_SECONDS",
    "AI_PARSE_TOTAL",
    "CONTENT_TYPE_LATEST",
    "DEPENDENCY_CHECK_DURATION_SECONDS",
    "DEPENDENCY_UP",
    "HEALTH_STATUS",
    "HTTP_REQUESTS_IN_PROGRESS",
    "HTTP_REQUESTS_TOTAL",
    "HTTP_REQUEST_DURATION_SECONDS",
    "observe_admin_login",
    "observe_ai_apply",
    "observe_ai_parse",
    "observe_http_request",
    "render_latest",
]
