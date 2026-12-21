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

from ...integrations.ai_commands import (
    ACTION_LABELS,
    TYPE_LABELS,
    AiError,
    analyze_command,
    apply_command,
    build_system_prompt,
    cancel_pending,
    create_pending,
    format_parsed,
    get_pending,
    parse_command,
    pop_pending,
    with_candidate,
)
from ...infrastructure.config import ADMINS
from ...infrastructure.logging_setup import get_logger
from ...infrastructure.state import StateUnavailable
from .filters import admin_only

logger = get_logger(__name__)
router = Router()


def _keyboard(
    pending_id: str,
    candidates: list | None = None,
    *,
    confirm: bool = True,
) -> InlineKeyboardMarkup:
    rows = []
    for candidate in candidates or []:
        code = "p" if candidate["kind"] == "product" else "s"
        label = (
            ("Товар" if code == "p" else "Услуга")
            + f": {candidate['name']}"
            + ("" if candidate["active"] else " (скрыт)")
            + f" · {candidate['score']}%"
        )
        if len(label) > 60:
            label = label[:59] + "…"
        rows.append(
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"ai:pick:{pending_id}:{code}:{candidate['id']}",
                )
            ]
        )
    last = []
    if confirm:
        last.append(
            InlineKeyboardButton(
                text="✅ Подтвердить", callback_data=f"ai:confirm:{pending_id}"
            )
        )
    last.append(
        InlineKeyboardButton(
            text="❌ Отмена", callback_data=f"ai:cancel:{pending_id}"
        )
    )
    rows.append(last)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _parsed_block(parsed: dict) -> str:
    return f"<pre>{html.escape(format_parsed(parsed))}</pre>"


def _candidates_block(candidates: list[dict]) -> str:
    lines = []
    for candidate in candidates:
        kind_label = TYPE_LABELS.get(candidate["kind"], candidate["kind"])
        hidden = "" if candidate["active"] else " (скрыт)"
        lines.append(
            f"• {html.escape(kind_label)} «{html.escape(candidate['name'])}»"
            f"{hidden} — {candidate['score']}%"
        )
    return "\n\nПохожие позиции каталога:\n" + "\n".join(lines)


async def _drop_pending(pending_id: str) -> None:
    """Удаляет заявку, если она ещё нужна; ошибка Redis не должна мешать ответу."""
    try:
        await cancel_pending(pending_id)
    except StateUnavailable:
        pass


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
        # Каталог для промпта читаем из PostgreSQL асинхронно, а синхронный
        # вызов Ollama уводим в отдельный поток, чтобы не блокировать loop.
        system_prompt = await build_system_prompt(text)
        parsed = await asyncio.to_thread(
            parse_command, text, system_prompt=system_prompt
        )
    except AiError as exc:
        logger.warning(
            "ai_parse_failed",
            source="telegram",
            error=str(exc),
            text_length=len(text),
        )
        return await m.answer(
            f"⚠️ {html.escape(str(exc))}", parse_mode="HTML"
        )
    except Exception as exc:
        logger.exception(
            "ai_parse_failed",
            source="telegram",
            error=str(exc),
            text_length=len(text),
        )
        return await m.answer(
            f"⚠️ Не удалось разобрать команду: {html.escape(str(exc))}",
            parse_mode="HTML",
        )

    try:
        pending_id = await create_pending(
            parsed, source="telegram", user_id=m.from_user.id, text=text
        )
    except StateUnavailable as exc:
        logger.error(
            "ai_pending_save_failed", source="telegram", error=str(exc)
        )
        return await m.answer(
            f"⚠️ {html.escape(str(exc))}", parse_mode="HTML"
        )
    logger.info(
        "ai_parse_succeeded",
        source="telegram",
        pending_id=pending_id,
        action=parsed.get("action"),
        item_type=parsed.get("item_type"),
    )
    label = ACTION_LABELS.get(parsed["action"], parsed["action"])
    type_label = TYPE_LABELS.get(parsed["item_type"], parsed["item_type"])
    category = parsed.get("category") or "другое"

    if parsed["action"] == "unknown" or not parsed.get("name"):
        await _drop_pending(pending_id)
        return await m.answer(
            "🧠 <b>Разобрано нейросетью</b>\n"
            f"{_parsed_block(parsed)}\n"
            "Действие не распознано — изменения не применены.",
            parse_mode="HTML",
        )

    analysis = await analyze_command(parsed)
    candidates = analysis["candidates"]
    confidence = analysis["confidence"]
    suggest = candidates if candidates and confidence < 85 else []
    extra = _candidates_block(suggest) if suggest else ""
    header = (
        "🧠 <b>Разобрано нейросетью</b>\n"
        f"{_parsed_block(parsed)}\n"
        f"Тип: <b>{html.escape(type_label)}</b> · "
        f"категория: <b>{html.escape(category)}</b>\n"
        f"Действие: <b>{html.escape(label)}</b>"
    )
    if suggest:
        header += f"\nСовпадение с каталогом: <b>{confidence}%</b>"

    if not analysis["can_apply"]:
        if not candidates:
            await _drop_pending(pending_id)
            return await m.answer(
                f"{header}\n\n"
                "Похожих позиций в каталоге не найдено — изменения не применены. "
                "Уточните название.",
                parse_mode="HTML",
            )
        return await m.answer(
            f"{header}{extra}\n\n"
            "Совпадение неуверенное — выберите подходящую позицию или отмените.",
            reply_markup=_keyboard(pending_id, suggest, confirm=False),
            parse_mode="HTML",
        )

    await m.answer(
        f"{header}{extra}\n\n"
        "Подтвердить изменение каталога?",
        reply_markup=_keyboard(pending_id, suggest),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("ai:"))
async def ai_decision(cq: CallbackQuery):
    parts = (cq.data or "").split(":")
    if len(parts) < 3 or parts[0] != "ai":
        return await cq.answer("Некорректная команда", show_alert=True)

    _, decision, pending_id = parts[0], parts[1], parts[2]
    kind_code = candidate_raw = None
    if decision == "pick":
        if len(parts) != 5:
            return await cq.answer("Некорректная команда", show_alert=True)
        kind_code, candidate_raw = parts[3], parts[4]
    elif len(parts) != 3 or decision not in ("confirm", "cancel"):
        return await cq.answer("Неизвестное действие", show_alert=True)

    try:
        item = await get_pending(pending_id)
    except StateUnavailable as exc:
        return await cq.answer(str(exc), show_alert=True)
    if not item or item["source"] != "telegram":
        return await cq.answer(
            "Заявка не найдена или истекла. Отправьте команду заново.",
            show_alert=True,
        )
    if cq.from_user.id not in ADMINS:
        return await cq.answer("Нет доступа", show_alert=True)
    if item["user_id"] != cq.from_user.id:
        return await cq.answer("Эта заявка создана другим админом", show_alert=True)

    parsed = item["parsed"]
    if decision == "pick":
        kind = {"p": "product", "s": "service"}.get(kind_code)
        if not kind:
            return await cq.answer("Неизвестный тип кандидата", show_alert=True)
        try:
            parsed = await with_candidate(parsed, kind, candidate_raw)
        except AiError as exc:
            return await cq.answer(str(exc), show_alert=True)

    parsed_block = _parsed_block(parsed)

    if decision == "cancel":
        try:
            removed = await cancel_pending(pending_id)
        except StateUnavailable as exc:
            logger.warning(
                "ai_decision_state_unavailable",
                decision=decision,
                pending_id=pending_id,
                error=str(exc),
            )
            return await cq.answer(str(exc), show_alert=True)
        if not removed:
            return await cq.answer(
                "Заявка не найдена или истекла. Отправьте команду заново.",
                show_alert=True,
            )
        logger.info(
            "ai_pending_cancelled",
            source="telegram",
            pending_id=pending_id,
        )
        if cq.message:
            await cq.message.edit_text(
                f"❌ Действие отменено.\n{parsed_block}",
                reply_markup=None,
                parse_mode="HTML",
            )
        return await cq.answer("Отменено")

    # Атомарно забираем заявку: при нескольких экземплярах применить её
    # сможет только один обработчик, остальные увидят «истекла».
    try:
        popped = await pop_pending(pending_id)
    except StateUnavailable as exc:
        return await cq.answer(str(exc), show_alert=True)
    if popped is None:
        return await cq.answer(
            "Заявка не найдена или истекла. Отправьте команду заново.",
            show_alert=True,
        )
    if decision == "confirm":
        parsed = popped["parsed"]
    try:
        result = await apply_command(parsed)
    except Exception as exc:
        logger.exception(
            "ai_confirm_apply_failed",
            pending_id=pending_id,
            decision=decision,
            error=str(exc),
        )
        if cq.message:
            await cq.message.edit_text(
                f"⚠️ Не удалось применить команду: {html.escape(str(exc))}\n\n{parsed_block}",
                reply_markup=None,
                parse_mode="HTML",
            )
        return await cq.answer("Ошибка применения", show_alert=True)
    logger.info(
        "ai_decision_applied",
        pending_id=pending_id,
        decision=decision,
        ok=bool(result.get("ok")),
        action=result.get("action"),
    )
    prefix = "✅" if result["ok"] else "⚠️"
    if cq.message:
        await cq.message.edit_text(
            f"{prefix} {html.escape(result['message'])}\n\n{parsed_block}",
            reply_markup=None,
            parse_mode="HTML",
        )
    await cq.answer(
        "Выбрано и применено" if decision == "pick" else "Готово",
        show_alert=False if result["ok"] else True,
    )
