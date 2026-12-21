"""Временное состояние приложения (Redis): заявки AI и лимиты входа.

При заданном ``REDIS_URL`` состояние хранится в Redis: оно переживает
перезапуск процесса и разделяется между несколькими экземплярами приложения.
Если ``REDIS_URL`` пуст, используется ``MemoryState`` — только для разработки
и тестов (не разделяется между процессами и теряется при перезапуске).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from redis import asyncio as redis_async
from redis.exceptions import RedisError

from .config import REDIS_TIMEOUT, REDIS_URL
from .logging_setup import get_logger

logger = get_logger(__name__)

_PREFIX = os.getenv("REDIS_KEY_PREFIX", "lira_beauty").strip() or "lira_beauty"
_KEY_PREFIX = f"{_PREFIX}:"
PENDING_PREFIX = _KEY_PREFIX + "ai:pending:"
LOGIN_FAIL_PREFIX = _KEY_PREFIX + "admin:login-fail:"

# Атомарно читает и удаляет JSON-значение: подтвердить заявку сможет
# только один экземпляр/обработчик, даже если запросы пришли одновременно.
_POP_JSON_SCRIPT = """
local value = redis.call('GET', KEYS[1])
if value then
    redis.call('DEL', KEYS[1])
end
return value
"""

# Удаляет устаревшие попытки входа и возвращает число оставшихся.
_LOGIN_COUNT_SCRIPT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
local count = redis.call('ZCARD', KEYS[1])
if count > 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return count
"""


class StateUnavailable(RuntimeError):
    """Хранилище временного состояния (Redis) недоступно."""


def _short_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= 200 else text[:197] + "…"


def redis_label(url: str) -> str:
    """Безопасная подпись Redis URL без пароля (для логов и health-check)."""
    value = (url or "").strip()
    if not value:
        return "память процесса"
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        return "redis://?"
    netloc = host
    if parsed.username:
        netloc = f"{parsed.username}@{netloc}"
    if port:
        netloc += f":{port}"
    return urlunsplit((parsed.scheme or "redis", netloc, parsed.path, "", ""))


def pending_key(pending_id: str) -> str:
    return PENDING_PREFIX + pending_id


def login_failure_key(ip: str) -> str:
    return LOGIN_FAIL_PREFIX + ip


class StateStore(Protocol):
    async def set_json(self, key: str, value: Any, ttl: int) -> None: ...
    async def get_json(self, key: str) -> Any | None: ...
    async def pop_json(self, key: str) -> Any | None: ...
    async def delete(self, key: str) -> bool: ...
    async def login_failures(self, ip: str, window: int) -> int: ...
    async def record_login_failure(self, ip: str, window: int) -> None: ...
    async def clear_login_failures(self, ip: str) -> None: ...
    async def check(self) -> dict: ...
    async def close(self) -> None: ...


class MemoryState:
    """Локальное хранилище в памяти процесса (fallback без REDIS_URL)."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._values: dict[str, tuple[str, float]] = {}
        self._hits: dict[str, list[float]] = {}

    def _live(self, key: str) -> str | None:
        entry = self._values.get(key)
        if entry is None:
            return None
        raw, expires = entry
        if expires <= self._clock():
            self._values.pop(key, None)
            return None
        return raw

    async def set_json(self, key: str, value: Any, ttl: int) -> None:
        self._values[key] = (
            json.dumps(value, ensure_ascii=False),
            self._clock() + max(1, int(ttl)),
        )

    async def get_json(self, key: str) -> Any | None:
        raw = self._live(key)
        return json.loads(raw) if raw is not None else None

    async def pop_json(self, key: str) -> Any | None:
        raw = self._live(key)
        self._values.pop(key, None)
        return json.loads(raw) if raw is not None else None

    async def delete(self, key: str) -> bool:
        return self._values.pop(key, None) is not None

    async def login_failures(self, ip: str, window: int) -> int:
        key = login_failure_key(ip)
        now = self._clock()
        attempts = [t for t in self._hits.get(key, []) if t > now - window]
        if attempts:
            self._hits[key] = attempts
        else:
            self._hits.pop(key, None)
        return len(attempts)

    async def record_login_failure(self, ip: str, window: int) -> None:
        key = login_failure_key(ip)
        now = self._clock()
        attempts = [t for t in self._hits.get(key, []) if t > now - window]
        attempts.append(now)
        self._hits[key] = attempts

    async def clear_login_failures(self, ip: str) -> None:
        self._hits.pop(login_failure_key(ip), None)

    async def check(self) -> dict:
        return {
            "ok": False,
            "detail": (
                "REDIS_URL не задан — состояние в памяти процесса "
                f"(записей: {len(self._values)}); для нескольких экземпляров нужен Redis"
            ),
        }

    async def close(self) -> None:
        self._values.clear()
        self._hits.clear()


class RedisState:
    """Асинхронное хранилище состояния в Redis с пулом соединений и таймаутами."""

    def __init__(
        self,
        url: str = REDIS_URL,
        *,
        timeout: float = REDIS_TIMEOUT,
        client: Any | None = None,
        max_connections: int = 32,
    ):
        self.url = (url or "").strip()
        self.timeout = float(timeout)
        self.label = redis_label(self.url)
        self._client = client or redis_async.from_url(
            self.url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=self.timeout,
            socket_timeout=self.timeout,
            health_check_interval=30,
            max_connections=max_connections,
        )

    def _unavailable(self, exc: Exception) -> StateUnavailable:
        return StateUnavailable(
            f"Хранилище состояния Redis недоступно ({self.label}): {_short_error(exc)}"
        )

    async def set_json(self, key: str, value: Any, ttl: int) -> None:
        try:
            await self._client.set(
                key,
                json.dumps(value, ensure_ascii=False),
                ex=max(1, int(ttl)),
            )
        except RedisError as exc:
            raise self._unavailable(exc) from exc

    async def get_json(self, key: str) -> Any | None:
        try:
            raw = await self._client.get(key)
        except RedisError as exc:
            raise self._unavailable(exc) from exc
        return json.loads(raw) if raw is not None else None

    async def pop_json(self, key: str) -> Any | None:
        try:
            raw = await self._client.eval(_POP_JSON_SCRIPT, 1, key)
        except RedisError as exc:
            raise self._unavailable(exc) from exc
        return json.loads(raw) if raw is not None else None

    async def delete(self, key: str) -> bool:
        try:
            return bool(await self._client.delete(key))
        except RedisError as exc:
            raise self._unavailable(exc) from exc

    async def login_failures(self, ip: str, window: int) -> int:
        now = time.time()
        try:
            count = await self._client.eval(
                _LOGIN_COUNT_SCRIPT,
                1,
                login_failure_key(ip),
                f"{now - window:.6f}",
                int(window),
            )
        except RedisError as exc:
            raise self._unavailable(exc) from exc
        return int(count or 0)

    async def record_login_failure(self, ip: str, window: int) -> None:
        now = time.time()
        key = login_failure_key(ip)
        member = f"{time.time_ns()}:{uuid.uuid4().hex}"
        try:
            async with self._client.pipeline(transaction=False) as pipe:
                pipe.zadd(key, {member: now})
                pipe.zremrangebyscore(key, "-inf", now - window)
                pipe.expire(key, max(1, int(window)))
                await pipe.execute()
        except RedisError as exc:
            raise self._unavailable(exc) from exc

    async def clear_login_failures(self, ip: str) -> None:
        try:
            await self._client.delete(login_failure_key(ip))
        except RedisError as exc:
            raise self._unavailable(exc) from exc

    async def check(self) -> dict:
        try:
            pong = await self._client.ping()
        except RedisError as exc:
            return {"ok": False, "detail": f"{self.label}: {_short_error(exc)}"}
        return {
            "ok": bool(pong),
            "detail": f"Redis {self.label}: PING {'ok' if pong else 'нет ответа'}",
        }

    async def close(self) -> None:
        close = getattr(self._client, "aclose", None) or getattr(
            self._client, "close", None
        )
        if close is None:
            return
        try:
            await close()
        except Exception:
            pass


_store: StateStore | None = None
_store_lock = threading.Lock()


def get_state_store() -> StateStore:
    """Возвращает общее хранилище состояния (Redis или память процесса)."""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                if REDIS_URL:
                    _store = RedisState(REDIS_URL, timeout=REDIS_TIMEOUT)
                else:
                    logger.warning(
                        "redis_url_missing",
                        detail=(
                            "REDIS_URL не задан: временное состояние хранится в "
                            "памяти процесса и не разделяется между экземплярами"
                        ),
                    )
                    _store = MemoryState()
    return _store


def set_state_store(store: StateStore | None) -> None:
    """Подменяет хранилище состояния (используется в тестах)."""
    global _store
    with _store_lock:
        _store = store


async def close_state() -> None:
    """Закрывает пул соединений хранилища состояния при остановке процесса."""
    global _store
    with _store_lock:
        store, _store = _store, None
    if store is not None:
        await store.close()


__all__ = [
    "LOGIN_FAIL_PREFIX",
    "PENDING_PREFIX",
    "MemoryState",
    "RedisState",
    "StateStore",
    "StateUnavailable",
    "close_state",
    "get_state_store",
    "login_failure_key",
    "pending_key",
    "redis_label",
    "set_state_store",
]
