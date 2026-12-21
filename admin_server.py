"""Отдельный запуск веб-админ-панели: python admin_server.py.

Поднимает только /admin и /admin/api/* — без Mini App API и без Telegram-polling.
Порт по умолчанию ADMIN_PORT (PORT + 1), можно переопределить флагом --port.
Бот создаётся без polling: он нужен только для проверок Telegram и тестового счёта.

Служебный сервер (/metrics и детальный /health) по умолчанию НЕ запускается,
чтобы не занимать METRICS_PORT одновременно с bot.py/api_server.py. При
необходимости его можно поднять явно: ``--metrics-port 9091``.
"""

import argparse
import asyncio

from aiogram import Bot
from aiohttp import web

from lira_beaty.admin import create_admin_app
from lira_beaty.integrations.ai_commands import close_ollama
from lira_beaty.infrastructure.config import (
    ADMIN_PASSWORD,
    ADMIN_PORT,
    METRICS_HOST,
    TOKEN,
)
from lira_beaty.infrastructure.database import close_db, init_db
from lira_beaty.infrastructure.logging_setup import get_logger, setup_logging
from lira_beaty.infrastructure.state import close_state
from lira_beaty.web.routes.observability import (
    start_observability_server,
    stop_observability_server,
)

logger = get_logger(__name__)


async def main(
    host: str = "0.0.0.0",
    port: int | None = None,
    metrics_host: str | None = None,
    metrics_port: int = 0,
) -> None:
    port = ADMIN_PORT if port is None else port
    metrics_host = metrics_host or METRICS_HOST
    await init_db()
    bot = Bot(TOKEN) if TOKEN else None
    app = create_admin_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    observability_runner = None
    try:
        await web.TCPSite(runner, host, port).start()
        if metrics_port and metrics_port > 0:
            observability_runner = await start_observability_server(
                metrics_host, metrics_port
            )
        if not ADMIN_PASSWORD:
            logger.warning("admin_password_missing")
        logger.info("admin_server_started", host=host, port=port)
        await asyncio.Event().wait()
    finally:
        await stop_observability_server(observability_runner)
        await runner.cleanup()
        if bot is not None:
            await bot.session.close()
        close_ollama()
        await close_state()
        await close_db()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Отдельный запуск админ-панели")
    parser.add_argument(
        "--host", default="0.0.0.0", help="адрес прослушивания (по умолчанию 0.0.0.0)"
    )
    parser.add_argument(
        "--port", type=int, default=None, help="порт (по умолчанию ADMIN_PORT)"
    )
    parser.add_argument(
        "--metrics-host",
        default=METRICS_HOST,
        help=f"адрес служебного сервера метрик (по умолчанию {METRICS_HOST})",
    )
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=0,
        help=(
            "порт служебного сервера /metrics и /health; "
            "0 (по умолчанию) — не запускать, чтобы не конфликтовать с основным приложением"
        ),
    )
    return parser


def run() -> None:
    args = build_parser().parse_args()
    setup_logging()
    asyncio.run(main(args.host, args.port, args.metrics_host, args.metrics_port))


if __name__ == "__main__":
    run()
