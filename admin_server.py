"""Отдельный запуск веб-админ-панели: python admin_server.py.

Поднимает только /admin и /admin/api/* — без Mini App API и без Telegram-polling.
Порт по умолчанию ADMIN_PORT (PORT + 1), можно переопределить флагом --port.
Бот создаётся без polling: он нужен только для проверок Telegram и тестового счёта.
"""

import argparse
import asyncio

from aiogram import Bot
from aiohttp import web

from lira_beaty.admin import create_admin_app
from lira_beaty.integrations.ai_commands import close_ollama
from lira_beaty.infrastructure.config import ADMIN_PASSWORD, ADMIN_PORT, TOKEN
from lira_beaty.infrastructure.database import close_db, init_db
from lira_beaty.infrastructure.logging_setup import get_logger, setup_logging
from lira_beaty.infrastructure.state import close_state

logger = get_logger(__name__)


async def main(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = ADMIN_PORT if port is None else port
    await init_db()
    bot = Bot(TOKEN) if TOKEN else None
    app = create_admin_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    if not ADMIN_PASSWORD:
        logger.warning("admin_password_missing")
    logger.info("admin_server_started", host=host, port=port)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        if bot is not None:
            await bot.session.close()
        close_ollama()
        await close_state()
        await close_db()


def run() -> None:
    parser = argparse.ArgumentParser(description="Отдельный запуск админ-панели")
    parser.add_argument(
        "--host", default="0.0.0.0", help="адрес прослушивания (по умолчанию 0.0.0.0)"
    )
    parser.add_argument(
        "--port", type=int, default=None, help="порт (по умолчанию ADMIN_PORT)"
    )
    args = parser.parse_args()
    setup_logging()
    asyncio.run(main(args.host, args.port))


if __name__ == "__main__":
    run()
