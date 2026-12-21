"""Запуск только веб-части: Mini App API, статика и админ-панель, без polling.

Порт по умолчанию берётся из PORT (.env), можно переопределить флагом --port.
Telegram-бот создаётся только как клиент Bot API (для счетов и проверок),
опрос обновлений (polling) не запускается.
"""

import argparse
import asyncio
from pathlib import Path

from aiogram import Bot
from aiohttp import web

from lira_beaty.integrations.ai_commands import close_ollama
from lira_beaty.main import write_client_config
from lira_beaty.infrastructure.config import METRICS_HOST, METRICS_PORT, PORT, TOKEN
from lira_beaty.infrastructure.database import close_db, init_db
from lira_beaty.infrastructure.logging_setup import get_logger, setup_logging
from lira_beaty.infrastructure.state import close_state
from lira_beaty.web.app import create_app
from lira_beaty.web.routes.observability import (
    start_observability_server,
    stop_observability_server,
)

logger = get_logger(__name__)


def build_app(static_dir: Path | None = None, bot=None) -> web.Application:
    """Собирает полное веб-приложение (Mini App API + админ-панель)."""
    static_dir = static_dir or (
        Path(__file__).parent / "lira_beaty" / "web" / "static"
    )
    static_dir.mkdir(parents=True, exist_ok=True)
    write_client_config(static_dir)
    return create_app(bot, static_dir)


async def main(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = PORT if port is None else port
    await init_db()
    bot = Bot(TOKEN) if TOKEN else None
    app = build_app(bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    observability_runner = None
    try:
        await web.TCPSite(runner, host, port).start()
        # /metrics и детальный /health — на отдельном внутреннем порту
        # (METRICS_HOST:METRICS_PORT), а не на публичном PORT.
        observability_runner = await start_observability_server(
            METRICS_HOST, METRICS_PORT
        )
        logger.info("web_server_started", host=host, port=port)
        await asyncio.Event().wait()
    finally:
        await stop_observability_server(observability_runner)
        await runner.cleanup()
        if bot is not None:
            await bot.session.close()
        close_ollama()
        await close_state()
        await close_db()


def run() -> None:
    parser = argparse.ArgumentParser(
        description="Запуск только веб-части (Mini App API + админ-панель)"
    )
    parser.add_argument(
        "--host", default="0.0.0.0", help="адрес прослушивания (по умолчанию 0.0.0.0)"
    )
    parser.add_argument(
        "--port", type=int, default=None, help="порт (по умолчанию PORT)"
    )
    args = parser.parse_args()
    setup_logging()
    asyncio.run(main(args.host, args.port))


if __name__ == "__main__":
    run()
