"""AI-ассистент в Telegram: разбор, подтверждение и применение команд."""

import asyncio
import html

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from ai_commands import (
    ACTION_LABELS,
    TYPE_LABELS,
    AiError,
    apply_command,
    cancel_pending,
    create_pending,
    format_parsed,
    get_pending,
    parse_command,
    pop_pending,
)
from config import ADMINS
from handlers.filters import admin_only

router = Router()


def _keyboard(pending_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить", callback_data=f"ai:confirm:{pending_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отмена", callback_data=f"ai:cancel:{pending_id}"
                ),
            ]
        ]
    )


def _parsed_block(parsed: dict) -> str:
    return f"<pre>{html.escape(format_parsed(parsed))}</pre>"


@router.message(admin_only, F.text)
async def ai_text(m: Message):
    text = (m.text or "").strip()
    if not text or text.startswith("/"):
        return

    try:
        await m.bot.send_chat_action(m.chat.id, "typing")
    except Exception:
        pass
    try:
        parsed = await asyncio.to_thread(parse_command, text)
    except AiError as exc:
        return await m.answer(
            f"⚠️ {html.escape(str(exc))}", parse_mode="HTML"
        )
    except Exception as exc:
        return await m.answer(
            f"⚠️ Не удалось разобрать команду: {html.escape(str(exc))}",
            parse_mode="HTML",
        )

    pending_id = create_pending(
        parsed, source="telegram", user_id=m.from_user.id, text=text
    )
    label = ACTION_LABELS.get(parsed["action"], parsed["action"])
    type_label = TYPE_LABELS.get(parsed["item_type"], parsed["item_type"])
    category = parsed.get("category") or "другое"

    if parsed["action"] == "unknown" or not parsed.get("name"):
        cancel_pending(pending_id)
        return await m.answer(
            "🧠 <b>Разобрано нейросетью</b>\n"
            f"{_parsed_block(parsed)}\n"
            "Действие не распознано — изменения не применены.",
            parse_mode="HTML",
        )

    await m.answer(
        "🧠 <b>Разобрано нейросетью</b>\n"
        f"{_parsed_block(parsed)}\n"
        f"Тип: <b>{html.escape(type_label)}</b> · "
        f"категория: <b>{html.escape(category)}</b>\n"
        f"Действие: <b>{html.escape(label)}</b>\n\n"
        "Подтвердить изменение каталога?",
        reply_markup=_keyboard(pending_id),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("ai:"))
async def ai_decision(cq: CallbackQuery):
    parts = (cq.data or "").split(":", 2)
    if len(parts) != 3:
        return await cq.answer("Некорректная команда", show_alert=True)

    _, decision, pending_id = parts
    item = get_pending(pending_id)
    if not item or item["source"] != "telegram":
        return await cq.answer(
            "Заявка не найдена или истекла. Отправьте команду заново.",
            show_alert=True,
        )
    if cq.from_user.id not in ADMINS:
        return await cq.answer("Нет доступа", show_alert=True)
    if item["user_id"] != cq.from_user.id:
        return await cq.answer("Эта заявка создана другим админом", show_alert=True)

    parsed_block = _parsed_block(item["parsed"])

    if decision == "cancel":
        cancel_pending(pending_id)
        if cq.message:
            await cq.message.edit_text(
                f"❌ Действие отменено.\n{parsed_block}",
                reply_markup=None,
                parse_mode="HTML",
            )
        return await cq.answer("Отменено")

    if decision != "confirm":
        return await cq.answer("Неизвестное действие", show_alert=True)

    pop_pending(pending_id)
    try:
        result = apply_command(item["parsed"])
    except Exception as exc:
        if cq.message:
            await cq.message.edit_text(
                f"⚠️ Не удалось применить команду: {html.escape(str(exc))}\n\n{parsed_block}",
                reply_markup=None,
                parse_mode="HTML",
            )
        return await cq.answer("Ошибка применения", show_alert=True)
    prefix = "✅" if result["ok"] else "⚠️"
    if cq.message:
        await cq.message.edit_text(
            f"{prefix} {html.escape(result['message'])}\n\n{parsed_block}",
            reply_markup=None,
            parse_mode="HTML",
        )
    await cq.answer(
        "Готово" if result["ok"] else "Не применено",
        show_alert=not result["ok"],
    )
