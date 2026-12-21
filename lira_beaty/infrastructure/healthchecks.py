"""Проверки доступности зависимостей для /health и /metrics.

Проверяются три зависимости:
- PostgreSQL (обязательная);
- Redis (обязательная, если задан REDIS_URL; иначе — degraded: память процесса);
- Ollama (необязательная: без неё каталог и запись работают, AI-ассистент — нет).

Все проверки выполняются параллельно с ограничением по времени.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from sqlalchemy import text

from . import database, metrics, state
from .logging_setup import get_logger

logger = get_logger(__name__)

# Сколько секунд ждать одну проверку зависимости.
CHECK_TIMEOUT = 8.0

# Числовое значение для метрики lira_health_status.
_STATUS_SCORE = {"ok": 1.0, "degraded": 0.5, "unhealthy": 0.0}


def _short_error(exc: Exception) -> str:
    value = f"{type(exc).__name__}: {exc}"
    return value if len(value) <= 200 else value[:197] + "…"


async def check_database() -> dict:
    async with database.async_session() as session:
        await session.execute(text("select 1"))
    return {
        "ok": True,
        "status": "ok",
        "detail": f"PostgreSQL {database.DATABASE_LABEL}: select 1 ok",
    }


async def check_redis() -> dict:
    store = state.get_state_store()
    result = await store.check()
    detail = result.get("detail", "")
    if isinstance(store, state.MemoryState):
        # Приложение работает, но состояние не разделяется между экземплярами.
        return {"ok": True, "status": "degraded", "detail": detail}
    if result.get("ok"):
        return {"ok": True, "status": "ok", "detail": detail}
    return {
        "ok": False,
        "status": "unhealthy",
        "detail": detail or "Redis недоступен",
    }


async def check_ollama() -> dict:
    # Ленивый импорт: ai_commands сам зависит от infrastructure.database/state.
    from ..integrations import ai_commands

    result = await asyncio.to_thread(ai_commands.check_ollama)
    if result.get("ok"):
        return {"ok": True, "status": "ok", "detail": result.get("detail", "")}
    return {
        "ok": False,
        "status": "degraded",
        "detail": result.get("detail", "Ollama недоступна"),
    }


async def _timed(coro, *, failure_status: str = "unhealthy") -> dict:
    """Выполняет проверку с таймаутом и добавляет latency_ms."""
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(coro, timeout=CHECK_TIMEOUT)
    except asyncio.TimeoutError:
        result = {
            "ok": False,
            "status": failure_status,
            "detail": f"превышен таймаут проверки {CHECK_TIMEOUT:g} с",
        }
    except Exception as exc:  # проверка не должна ронять /health и /metrics
        result = {
            "ok": False,
            "status": failure_status,
            "detail": _short_error(exc),
        }
    data = dict(result)
    data["ok"] = bool(data.get("ok"))
    data["status"] = data.get("status") or ("ok" if data["ok"] else failure_status)
    data["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return data


async def check_dependencies() -> dict[str, dict]:
    """Параллельно проверяет PostgreSQL, Redis и Ollama."""
    db_check, redis_check, ollama_check = await asyncio.gather(
        _timed(check_database()),
        _timed(check_redis()),
        _timed(check_ollama(), failure_status="degraded"),
    )
    return {
        "database": db_check,
        "redis": redis_check,
        "ollama": ollama_check,
    }


def overall_status(checks: dict[str, dict]) -> str:
    statuses = [
        check.get("status", "ok" if check.get("ok") else "unhealthy")
        for check in checks.values()
    ]
    if "unhealthy" in statuses:
        return "unhealthy"
    if "degraded" in statuses:
        return "degraded"
    return "ok"


def build_health_report(
    checks: dict[str, dict], status: str | None = None
) -> dict:
    overall = status or overall_status(checks)
    return {
        "status": overall,
        "ok": overall != "unhealthy",
        "service": "lira-beauty",
        "checked_at": datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "checks": checks,
    }


async def refresh_dependency_metrics() -> tuple[dict[str, dict], str]:
    """Проверяет зависимости и обновляет gauges/гистограммы Prometheus."""
    checks = await check_dependencies()
    status = overall_status(checks)
    for name, check in checks.items():
        metrics.DEPENDENCY_UP.labels(dependency=name).set(
            1.0 if check["ok"] else 0.0
        )
        metrics.DEPENDENCY_CHECK_DURATION_SECONDS.labels(
            dependency=name
        ).observe(max(0.0, check["latency_ms"]) / 1000.0)
    metrics.HEALTH_STATUS.set(_STATUS_SCORE[status])
    return checks, status


__all__ = [
    "CHECK_TIMEOUT",
    "build_health_report",
    "check_database",
    "check_dependencies",
    "check_ollama",
    "check_redis",
    "overall_status",
    "refresh_dependency_metrics",
]
