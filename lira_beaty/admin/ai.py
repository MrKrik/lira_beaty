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
    command_label,
    create_pending,
    get_pending,
    image_key_consumed,
    parse_command,
    pop_pending,
    store_image_temp,
    with_candidate,
)
from ..infrastructure import storage
from ..infrastructure.config import OLLAMA_MODEL
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.state import StateUnavailable

logger = get_logger(__name__)

MAX_COMMAND_TEXT = 1000
_MAX_TEXT_BYTES = 8192
_CHUNK_SIZE = 65536


class _AiUploadError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _err(message: str, status: int = 400) -> web.Response:
    """Локальный ответ об ошибке: не импортируем api.errors, чтобы избежать цикла."""
    return web.json_response({"error": message}, status=status)


async def _json_body(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


async def _read_part(part, limit: int) -> tuple[bytes, bool]:
    """Читает часть multipart до конца; (данные, превышен_ли_лимит)."""
    chunks: list[bytes] = []
    total = 0
    overflow = False
    while True:
        chunk = await part.read_chunk(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            overflow = True
            continue
        chunks.append(chunk)
    return (b"" if overflow else b"".join(chunks)), overflow


async def _read_ai_multipart(request: web.Request) -> dict:
    """Читает поля ``text`` и ``image`` из multipart-формы команды."""
    try:
        reader = await request.multipart()
    except Exception:
        raise _AiUploadError("Некорректные данные формы") from None
    text: str | None = None
    image: bytes | None = None
    image_seen = False
    limit = storage.max_image_bytes()
    try:
        while True:
            part = await reader.next()
            if part is None:
                break
            name = getattr(part, "name", None)
            if name == "text" and text is None:
                raw, overflow = await _read_part(part, _MAX_TEXT_BYTES)
                if overflow:
                    raise _AiUploadError(
                        f"Команда слишком длинная (максимум {MAX_COMMAND_TEXT} символов)"
                    )
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    raise _AiUploadError("Текст команды должен быть в UTF-8") from None
            elif name == "image" and not image_seen:
                image_seen = True
                raw, overflow = await _read_part(part, limit)
                if overflow:
                    raise _AiUploadError(
                        f"Файл слишком большой: максимум {storage.format_size(limit)}",
                        413,
                    )
                image = raw
            else:
                await _read_part(part, 64 * 1024 * 1024)
    except _AiUploadError:
        raise
    except Exception:
        raise _AiUploadError("Не удалось прочитать данные формы") from None
    if image is not None and not image:
        # Пустое поле файла из HTML-формы означает «файл не выбран».
        image = None
    return {"text": text, "image": image}


async def _read_ai_request(request: web.Request) -> dict:
    content_type = (getattr(request, "content_type", "") or "").lower()
    if content_type.startswith("multipart/"):
        return await _read_ai_multipart(request)
    body = await _json_body(request)
    if body is None:
        raise _AiUploadError("Некорректный JSON")
    return {"text": body.get("text"), "image": None}


async def ai_parse(request: web.Request) -> web.Response:
    try:
        form = await _read_ai_request(request)
    except _AiUploadError as exc:
        return _err(str(exc), exc.status)

    text = form.get("text")
    if not isinstance(text, str) or not text.strip():
        return _err("Введите текст команды")
    if len(text) > MAX_COMMAND_TEXT:
        return _err(
            f"Команда слишком длинная (максимум {MAX_COMMAND_TEXT} символов)"
        )

    image_bytes = form.get("image")
    image_key: str | None = None
    image_content_type: str | None = None
    if image_bytes is not None:
        try:
            image_key, image_content_type = await store_image_temp(image_bytes)
        except storage.ImageTooLarge as exc:
            return _err(str(exc), 413)
        except storage.ImageValidationError as exc:
            return _err(str(exc), 400)
        except storage.StorageUnavailable as exc:
            return _err(f"Хранилище изображений недоступно: {exc}", 503)
        except storage.StorageError as exc:
            return _err(f"Не удалось загрузить изображение: {exc}", 502)

    async def drop_temp_image() -> None:
        if image_key:
            await storage.delete_image_quiet(image_key)

    try:
        # Каталог для промпта читаем из PostgreSQL асинхронно, а синхронный
        # вызов Ollama уводим в отдельный поток, чтобы не блокировать loop.
        system_prompt = await build_system_prompt(text)
        parsed = await asyncio.to_thread(
            parse_command, text, system_prompt=system_prompt
        )
    except AiError as exc:
        await drop_temp_image()
        logger.warning("ai_parse_failed", error=str(exc), text_length=len(text))
        return web.json_response({"error": str(exc)}, status=503)
    except Exception as exc:
        await drop_temp_image()
        logger.exception("ai_parse_failed", error=str(exc), text_length=len(text))
        return web.json_response(
            {"error": f"Не удалось разобрать команду: {exc}"}, status=500
        )

    if (parsed.get("image_action") or "none") == "set" and not image_key:
        await drop_temp_image()
        logger.warning("ai_parse_image_missing", text_length=len(text))
        return _err("К команде с изображением нужно приложить файл изображения")

    analysis = await analyze_command(parsed)
    try:
        pending_id = await create_pending(
            parsed,
            source="web",
            text=text,
            image_key=image_key,
            image_content_type=image_content_type,
        )
    except StateUnavailable as exc:
        await drop_temp_image()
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
        image_attached=bool(image_key),
        image_action=parsed.get("image_action") or "none",
    )
    return web.json_response(
        {
            "id": pending_id,
            "parsed": parsed,
            "action": parsed["action"],
            "action_label": command_label(parsed),
            "item_type": parsed["item_type"],
            "item_type_label": TYPE_LABELS.get(
                parsed["item_type"], parsed["item_type"]
            ),
            "category": parsed["category"],
            "can_apply": analysis["can_apply"],
            "confidence": analysis["confidence"],
            "candidates": analysis["candidates"],
            "image_action": parsed.get("image_action") or "none",
            "image_attached": bool(image_key),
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
    image_key = popped.get("image_key") if isinstance(popped, dict) else None
    try:
        if image_key:
            result = await apply_command(
                parsed,
                image_key=image_key,
                image_content_type=popped.get("image_content_type"),
            )
        else:
            result = await apply_command(parsed)
    except Exception as exc:
        if image_key:
            await storage.delete_image_quiet(image_key)
        logger.exception(
            "ai_confirm_apply_failed", pending_id=pending_id, error=str(exc)
        )
        return web.json_response(
            {"ok": False, "message": f"Не удалось применить команду: {exc}"}, status=500
        )
    if image_key and not image_key_consumed(parsed, result):
        await storage.delete_image_quiet(image_key)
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
    image_key = item.get("image_key") if isinstance(item, dict) else None
    if image_key:
        await storage.delete_image_quiet(image_key)
    logger.info("ai_pending_cancelled", pending_id=pending_id, source="web")
    return web.json_response({"ok": True, "message": "Действие отменено."})
