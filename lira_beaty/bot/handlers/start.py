"""Команда /start: вход в Mini App."""

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from ...infrastructure.config import SALON, WEBAPP_URL

router = Router()


@router.message(CommandStart())
async def start(m: Message):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Записаться", web_app=WebAppInfo(url=WEBAPP_URL))]
        ]
    )
    await m.answer(
        f"Здравствуйте! Это {SALON}. Выберите услугу и удобное время — "
        "оплатить можно сразу в приложении.",
        reply_markup=kb,
    )
