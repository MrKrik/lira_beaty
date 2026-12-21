"""HTTP API AI-ассистента для админ-панели."""

import asyncio

from aiohttp import web

from ..integrations.ai_commands import (
    ACTION_LABELS,
    TYPE_LABELS,
    AiError,
    analyze_command,
    apply_command,
    build_system_prompt,
    cancel_pending,
    create_pending,
    get_pending,
    parse_command,
    pop_pending,
    with_candidate,
)
from ..infrastructure.config import OLLAMA_MODEL
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.state import StateUnavailable

logger = get_logger(__name__)


def _err(message: str, status: int = 400) -> web.Response:
    """Локальный ответ об ошибке: не импортируем api.errors, чтобы избежать цикла."""
    return web.json_response({"error": message}, status=status)


async def _json_body(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


async def ai_parse(request: web.Request) -> web.Response:
    body = await _json_body(request)
    if body is None:
        return _err("Некорректный JSON")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return _err("Введите текст команды")
    if len(text) > 1000:
        return _err("Команда слишком длинная (максимум 1000 символов)")

    try:
        # Каталог для промпта читаем из PostgreSQL асинхронно, а синхронный
        # вызов Ollama уводим в отдельный поток, чтобы не блокировать loop.
        system_prompt = await build_system_prompt(text)
        parsed = await asyncio.to_thread(
            parse_command, text, system_prompt=system_prompt
        )
    except AiError as exc:
        logger.warning("ai_parse_failed", error=str(exc), text_length=len(text))
        return web.json_response({"error": str(exc)}, status=503)
    except Exception as exc:
        logger.exception("ai_parse_failed", error=str(exc), text_length=len(text))
        return web.json_response(
            {"error": f"Не удалось разобрать команду: {exc}"}, status=500
        )

    analysis = await analyze_command(parsed)
    try:
        pending_id = await create_pending(parsed, source="web", text=text)
    except StateUnavailable as exc:
        logger.error("ai_pending_save_failed", error=str(exc))
        return _err(str(exc), 503)
    logger.info(
        "ai_parse_succeeded",
        action=parsed["action"],
        item_type=parsed["item_type"],
        pending_id=pending_id,
        model=OLLAMA_MODEL,
        can_apply=analysis["can_apply"],
        confidence=analysis["confidence"],
    )
    return web.json_response(
        {
            "id": pending_id,
            "parsed": parsed,
            "action": parsed["action"],
            "action_label": ACTION_LABELS.get(parsed["action"], parsed["action"]),
            "item_type": parsed["item_type"],
            "item_type_label": TYPE_LABELS.get(
                parsed["item_type"], parsed["item_type"]
            ),
            "category": parsed["category"],
            "can_apply": analysis["can_apply"],
            "confidence": analysis["confidence"],
            "candidates": analysis["candidates"],
            "model": OLLAMA_MODEL,
        }
    )


async def ai_confirm(request: web.Request) -> web.Response:
    body = await _json_body(request)
    pending_id = body.get("id") if body else None
    try:
        item = await get_pending(pending_id) if isinstance(pending_id, str) else None
    except StateUnavailable as exc:
        return _err(str(exc), 503)
    if not item or item["source"] != "web":
        return _err("Заявка не найдена или истекла", 404)
    parsed = item["parsed"]
    choice = body.get("choice") if body else None
    if choice is not None:
        if not isinstance(choice, dict):
            return _err("Некорректный выбор кандидата")
        try:
            parsed = await with_candidate(parsed, choice.get("kind"), choice.get("id"))
        except AiError as exc:
            return _err(str(exc))
    # Атомарно забираем заявку: при нескольких экземплярах применить её
    # сможет только один запрос, остальные получат 404 «истекла».
    try:
        popped = await pop_pending(pending_id)
    except StateUnavailable as exc:
        return _err(str(exc), 503)
    if popped is None:
        return _err("Заявка не найдена или истекла", 404)
    try:
        result = await apply_command(parsed)
    except Exception as exc:
        logger.exception(
            "ai_confirm_apply_failed", pending_id=pending_id, error=str(exc)
        )
        return web.json_response(
            {"ok": False, "message": f"Не удалось применить команду: {exc}"}, status=500
        )
    return web.json_response(result)


async def ai_cancel(request: web.Request) -> web.Response:
    body = await _json_body(request)
    pending_id = body.get("id") if body else None
    try:
        item = await get_pending(pending_id) if isinstance(pending_id, str) else None
    except StateUnavailable as exc:
        return _err(str(exc), 503)
    if not item or item["source"] != "web":
        return _err("Заявка не найдена или истекла", 404)
    try:
        removed = await cancel_pending(pending_id)
    except StateUnavailable as exc:
        return _err(str(exc), 503)
    if not removed:
        return _err("Заявка не найдена или истекла", 404)
    logger.info("ai_pending_cancelled", pending_id=pending_id, source="web")
    return web.json_response({"ok": True, "message": "Действие отменено."})
