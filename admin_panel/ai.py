"""HTTP API AI-ассистента для админ-панели."""

import asyncio

from aiohttp import web

from ai_commands import (
    ACTION_LABELS,
    TYPE_LABELS,
    AiError,
    apply_command,
    cancel_pending,
    create_pending,
    get_pending,
    parse_command,
    pop_pending,
)
from config import OLLAMA_MODEL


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
        parsed = await asyncio.to_thread(parse_command, text)
    except AiError as exc:
        return web.json_response({"error": str(exc)}, status=503)
    except Exception as exc:
        return web.json_response(
            {"error": f"Не удалось разобрать команду: {exc}"}, status=500
        )

    pending_id = create_pending(parsed, source="web", text=text)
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
            "can_apply": parsed["action"] != "unknown" and bool(parsed.get("name")),
            "model": OLLAMA_MODEL,
        }
    )


async def ai_confirm(request: web.Request) -> web.Response:
    body = await _json_body(request)
    pending_id = body.get("id") if body else None
    item = get_pending(pending_id) if isinstance(pending_id, str) else None
    if not item or item["source"] != "web":
        return _err("Заявка не найдена или истекла", 404)
    pop_pending(pending_id)
    try:
        result = apply_command(item["parsed"])
    except Exception as exc:
        return web.json_response(
            {"ok": False, "message": f"Не удалось применить команду: {exc}"}, status=500
        )
    return web.json_response(result)


async def ai_cancel(request: web.Request) -> web.Response:
    body = await _json_body(request)
    pending_id = body.get("id") if body else None
    item = get_pending(pending_id) if isinstance(pending_id, str) else None
    if not item or item["source"] != "web":
        return _err("Заявка не найдена или истекла", 404)
    cancel_pending(pending_id)
    return web.json_response({"ok": True, "message": "Действие отменено."})
