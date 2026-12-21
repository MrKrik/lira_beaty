"""Проверка работоспособности сервиса для админ-панели."""

import asyncio
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from aiogram import Bot
from aiogram.types import LabeledPrice
from aiohttp import web
from sqlalchemy import func, select, text

from ..integrations.ai_commands import check_ollama
from ..domain.booking import amount, free_slots
from ..infrastructure import database, state
from ..infrastructure.config import (
    API_BASE_URL,
    CLOSE_HOUR,
    CURRENCY,
    DAYS_AHEAD,
    HOLD_SECONDS,
    OPEN_HOUR,
    PORT,
    PROVIDER_TOKEN,
    SALON,
    SYMBOL,
    WEBAPP_URL,
)
from ..infrastructure.database import DATABASE_LABEL
from ..infrastructure.models import Booking, Promo, Service, User

STATIC_DIR = Path(__file__).parent.parent / "web" / "static"
API_BASE_RE = re.compile(r"""(?:API_BASE|["']API_BASE["'])\s*:\s*["']([^"']+)["']""")
PLACEHOLDER_MARKERS = ("ваш", "example", "user:password", "change_me")


def _check(ident: str, title: str, ok: bool, detail: str) -> dict:
    return {"id": ident, "title": title, "ok": bool(ok), "detail": detail}


def _api_base_from(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = API_BASE_RE.search(text)
    return match.group(1).strip() if match else ""


def _short_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= 200 else text[:197] + "…"


async def collect_health(bot: Bot | None) -> dict:
    checks = []

    try:
        async with database.async_session() as session:
            await session.execute(text("select 1"))
            counts = {
                "services": int(
                    await session.scalar(select(func.count()).select_from(Service))
                    or 0
                ),
                "users": int(
                    await session.scalar(select(func.count()).select_from(User)) or 0
                ),
                "bookings": int(
                    await session.scalar(select(func.count()).select_from(Booking))
                    or 0
                ),
                "promos": int(
                    await session.scalar(select(func.count()).select_from(Promo)) or 0
                ),
            }
        checks.append(
            _check(
                "database",
                "База данных",
                True,
                f"PostgreSQL {DATABASE_LABEL}: select 1 ok · услуги "
                f"{counts['services']} · клиенты {counts['users']} · записи "
                f"{counts['bookings']} · промокоды {counts['promos']}",
            )
        )
    except Exception as exc:
        checks.append(_check("database", "База данных", False, _short_error(exc)))

    try:
        async with database.async_session() as session:
            services = int(
                await session.scalar(
                    select(func.count()).where(
                        Service.price > 0, Service.active == 1
                    )
                )
                or 0
            )
        checks.append(
            _check("catalog", "Каталог услуг", services > 0, f"Услуг с ценой: {services}")
        )
    except Exception as exc:
        checks.append(_check("catalog", "Каталог услуг", False, _short_error(exc)))

    try:
        state_status = await state.get_state_store().check()
    except Exception as exc:
        state_status = {"ok": False, "detail": _short_error(exc)}
    checks.append(
        _check(
            "redis",
            "Состояние (Redis)",
            state_status["ok"],
            state_status["detail"],
        )
    )

    index_file = STATIC_DIR / "index.html"
    config_file = STATIC_DIR / "config.js"
    local_file = STATIC_DIR / "config.local.js"
    generated = _api_base_from(config_file)
    override = _api_base_from(local_file)
    effective = override or generated
    low = effective.lower()
    placeholder = any(marker in low for marker in PLACEHOLDER_MARKERS)
    config_ok = index_file.exists() and bool(effective) and not placeholder
    parts = [
        f"index.html: {'найден' if index_file.exists() else 'НЕ найден'}",
        f"config.js: {'есть' if config_file.exists() else 'НЕТ'}",
    ]
    if local_file.exists():
        parts.append(
            "config.local.js: "
            + ("шаблон не заполнен" if placeholder else "переопределяет API_BASE")
        )
    parts.append(f"API_BASE: {effective or 'не задан'}")
    checks.append(
        _check("static", "Mini App и config.js", config_ok, " · ".join(parts))
    )

    if bot is None:
        checks.append(
            _check(
                "telegram",
                "Telegram Bot API",
                False,
                "бот не подключён к этому процессу (задайте BOT_TOKEN)",
            )
        )
        checks.append(
            _check(
                "updates",
                "Получение обновлений",
                False,
                "бот не подключён к этому процессу — проверка недоступна",
            )
        )
    else:
        try:
            me = await asyncio.wait_for(bot.get_me(), timeout=8)
            checks.append(
                _check(
                    "telegram",
                    "Telegram Bot API",
                    True,
                    f"@{me.username or '—'} (id {me.id})",
                )
            )
        except Exception as exc:
            checks.append(
                _check("telegram", "Telegram Bot API", False, _short_error(exc))
            )

        try:
            info = await asyncio.wait_for(bot.get_webhook_info(), timeout=8)
            polling = not info.url
            checks.append(
                _check(
                    "updates",
                    "Получение обновлений",
                    polling,
                    "polling: webhook не установлен"
                    if polling
                    else f"ВНИМАНИЕ: установлен webhook {info.url} — polling не получит обновления",
                )
            )
        except Exception as exc:
            checks.append(
                _check("updates", "Получение обновлений", False, _short_error(exc))
            )

    mode = "Telegram Stars (XTR)" if CURRENCY == "XTR" else f"Провайдер ({CURRENCY})"
    checks.append(
        _check(
            "payments",
            "Оплата",
            bool(CURRENCY),
            f"{mode} · {SYMBOL} · удержание брони {HOLD_SECONDS} с",
        )
    )

    try:
        today_slots = await free_slots(date.today().isoformat())
        tomorrow_slots = await free_slots(
            (date.today() + timedelta(days=1)).isoformat()
        )
        checks.append(
            _check(
                "schedule",
                "Расписание",
                CLOSE_HOUR > OPEN_HOUR and DAYS_AHEAD > 0,
                f"сегодня свободно {len(today_slots)} · завтра {len(tomorrow_slots)} · "
                f"окно {OPEN_HOUR:02d}:00–{CLOSE_HOUR:02d}:00 · горизонт {DAYS_AHEAD} дн.",
            )
        )
    except Exception as exc:
        checks.append(_check("schedule", "Расписание", False, _short_error(exc)))

    try:
        ollama_status = await asyncio.to_thread(check_ollama)
    except Exception as exc:
        ollama_status = {"ok": False, "detail": _short_error(exc)}
    checks.append(
        _check(
            "ollama",
            "AI-ассистент (Ollama)",
            ollama_status["ok"],
            ollama_status["detail"],
        )
    )

    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "server": {
            "salon": SALON,
            "api_base": API_BASE_URL,
            "webapp": WEBAPP_URL,
            "port": PORT,
            "db_path": DATABASE_LABEL,
        },
    }


async def health(request: web.Request) -> web.Response:
    return web.json_response(await collect_health(request.app.get("bot")))


async def invoice_check(request: web.Request) -> web.Response:
    """Создаёт тестовый счёт, не связанный ни с одной записью."""
    bot = request.app.get("bot")
    if bot is None:
        return web.json_response(
            {"ok": False, "error": "Бот не подключён к этому процессу (задайте BOT_TOKEN)"},
            status=503,
        )
    try:
        link = await asyncio.wait_for(
            bot.create_invoice_link(
                title="Проверка оплаты",
                description=f"{SALON}: тестовый счёт из админ-панели",
                payload=f"healthcheck-{int(time.time())}",
                provider_token=PROVIDER_TOKEN or None,
                currency=CURRENCY,
                prices=[LabeledPrice(label="Проверка оплаты", amount=amount(1))],
            ),
            timeout=15,
        )
    except Exception as exc:
        return web.json_response({"ok": False, "error": _short_error(exc)}, status=502)
    return web.json_response({"ok": True, "link": link})
