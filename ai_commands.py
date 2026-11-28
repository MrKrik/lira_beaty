"""AI-ассистент: разбор админских команд и изменения каталога товаров.

Модель возвращает строгий JSON по схеме ProductProfile. Разбор и применение
разделены: сначала команда показывается админу на подтверждение, и только
после подтверждения вызывается apply_command().
"""

import json
import time
import uuid
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from config import AI_PENDING_TTL, OLLAMA_HOST, OLLAMA_MODEL, OLLAMA_TIMEOUT, SYMBOL
from database import db

try:
    import ollama
except ImportError:  # пакет не установлен — сообщим об этом при разборе
    ollama = None


class AiError(RuntimeError):
    """Базовая ошибка AI-ассистента."""


class AiUnavailable(AiError):
    """Ollama недоступна или модель не установлена."""


class AiParseError(AiError):
    """Модель вернула некорректный ответ."""


class ProductProfile(BaseModel):
    action: Literal["publish", "delete", "update", "unknown"] = Field(
        description=(
            "Действие с товаром: publish (выложить/продать), delete (удалить/снять), "
            "update (изменить цену/описание), unknown (если действие непонятно)"
        )
    )
    name: str = Field(description="Название товара; пустая строка, если товар не определён")
    price: int = Field(description="Цена в рублях; 0, если цена не указана")


SYSTEM_PROMPT = """Ты парсер команд. Определи действие (action), название товара (name) и цену (price).

Правила для action:
- publish: выложить, добавить, выставить, продать, создать
- delete: удалить, убрать, снять с продажи
- update: изменить, поменять цену, обновить, сделать скидку
- unknown: если команда непонятна

Правила для name и price:
- name — название товара без лишних слов, в именительном падеже.
- price — целое число рублей без пробелов и знаков валюты.
- Если цена не указана, верни 0.
- Если товар не назван, верни пустую строку.

Примеры:
Текст: "Выложи наушники за 1500" -> {"action": "publish", "name": "наушники", "price": 1500}
Текст: "Сними с продажи стол" -> {"action": "delete", "name": "стол", "price": 0}
Текст: "Поменяй цену на клавиатуру на 3000" -> {"action": "update", "name": "клавиатура", "price": 3000}
"""

ACTION_LABELS = {
    "publish": "Добавить / выложить товар",
    "delete": "Снять товар с продажи",
    "update": "Изменить цену товара",
    "unknown": "Действие не распознано",
}

_pending: dict[str, dict] = {}


def format_parsed(parsed: dict) -> str:
    return json.dumps(parsed, ensure_ascii=False, indent=2)


def _short_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text if len(text) <= 300 else text[:297] + "…"


def _wrap_ollama_error(exc: Exception) -> AiUnavailable:
    text = str(exc)
    low = text.lower()
    if "not found" in low or "pull" in low:
        return AiUnavailable(
            f"Модель «{OLLAMA_MODEL}» не найдена. Выполните: ollama pull {OLLAMA_MODEL}"
        )
    if any(word in low for word in ("connect", "connection", "refused", "timeout", "timed out")):
        return AiUnavailable(
            f"Ollama недоступна по адресу {OLLAMA_HOST or 'http://localhost:11434'}: "
            f"{_short_error(exc)}"
        )
    return AiUnavailable(f"Ошибка Ollama: {_short_error(exc)}")


def parse_command(text: str, model: str | None = None) -> dict:
    """Разбирает текст команды моделью Ollama и возвращает dict по схеме."""
    text = " ".join((text or "").split())
    if not text:
        raise AiParseError("Пустой текст команды")
    if len(text) > 1000:
        raise AiParseError("Команда слишком длинная (максимум 1000 символов)")
    if ollama is None:
        raise AiUnavailable(
            "Не установлен пакет ollama. Выполните: pip install -r requirements.txt"
        )

    try:
        client = ollama.Client(
            host=OLLAMA_HOST or None,
            timeout=OLLAMA_TIMEOUT,
        )
        response = client.chat(
            model=model or OLLAMA_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
            format=ProductProfile.model_json_schema(),
            options={"temperature": 0},
        )
    except Exception as exc:
        raise _wrap_ollama_error(exc) from exc

    try:
        parsed = ProductProfile.model_validate_json(response.message.content)
    except (ValidationError, ValueError) as exc:
        raise AiParseError(f"Нейросеть вернула некорректный JSON: {_short_error(exc)}") from exc
    return parsed.model_dump()


def check_ollama() -> dict:
    """Быстрая проверка доступности Ollama и нужной модели для health-check."""
    if ollama is None:
        return {"ok": False, "detail": "пакет ollama не установлен"}
    try:
        client = ollama.Client(
            host=OLLAMA_HOST or None,
            timeout=min(OLLAMA_TIMEOUT, 10),
        )
        models = [item.model for item in client.list().models]
    except Exception as exc:
        return {
            "ok": False,
            "detail": f"Ollama недоступна ({OLLAMA_HOST or 'http://localhost:11434'}): {_short_error(exc)}",
        }
    if OLLAMA_MODEL in models:
        return {"ok": True, "detail": f"модель {OLLAMA_MODEL} доступна"}
    return {
        "ok": False,
        "detail": f"модель {OLLAMA_MODEL} не найдена; выполните ollama pull {OLLAMA_MODEL}",
    }


def _normalize_name(name: str) -> str:
    return " ".join((name or "").split()).strip(" \t\n\"'«»")


def _find_products(name: str) -> list:
    """Ищет товары без учёта регистра (SQLite lower() не работает с кириллицей)."""
    target = name.casefold()
    rows = db.execute("select * from products order by active desc, id").fetchall()
    exact = [row for row in rows if (row["name"] or "").strip().casefold() == target]
    if exact:
        return exact
    return [row for row in rows if target in (row["name"] or "").casefold()]


def _result(ok: bool, action: str, message: str, product_id: int | None = None) -> dict:
    return {
        "ok": ok,
        "action": action,
        "message": message,
        "product_id": product_id,
    }


def _ambiguous(action: str, matches: list) -> dict:
    names = ", ".join(f"«{row['name']}»" for row in matches[:5])
    return _result(
        False,
        action,
        f"Найдено несколько товаров: {names}. Уточните название.",
    )


def apply_command(parsed: dict) -> dict:
    """Применяет подтверждённую команду к каталогу товаров."""
    if not isinstance(parsed, dict):
        return _result(False, "unknown", "Некорректные данные команды")

    action = parsed.get("action")
    if action not in ACTION_LABELS:
        action = "unknown"
    name = _normalize_name(parsed.get("name", ""))
    try:
        price = int(parsed.get("price") or 0)
    except (TypeError, ValueError):
        price = 0

    if action == "unknown" or not name:
        return _result(
            False,
            action,
            "Не удалось определить действие или название товара.",
        )

    matches = _find_products(name)
    if len(matches) > 1:
        return _ambiguous(action, matches)

    if action == "publish":
        if price <= 0:
            return _result(False, action, "Для публикации нужна цена больше 0")
        if matches:
            product = matches[0]
            with db:
                db.execute(
                    "update products set price=?, active=1 where id=?",
                    (price, product["id"]),
                )
            return _result(
                True,
                action,
                f"Товар «{product['name']}» снова в продаже, цена {price} {SYMBOL}.",
                product["id"],
            )
        with db:
            cur = db.execute(
                "insert into products(name,category,price,old_price,emoji,description,sale,active) "
                "values(?,?,?,?,?,?,?,1)",
                (name, "Прочее", price, None, "🛍️", "Добавлено через AI-ассистент", None),
            )
        return _result(
            True,
            action,
            f"Товар «{name}» добавлен в каталог: {price} {SYMBOL}.",
            cur.lastrowid,
        )

    if action == "update":
        if price <= 0:
            return _result(False, action, "Для изменения цены нужно значение больше 0")
        if not matches:
            return _result(False, action, f"Товар «{name}» не найден")
        product = matches[0]
        old_price = product["price"]
        with db:
            db.execute("update products set price=? where id=?", (price, product["id"]))
        return _result(
            True,
            action,
            f"Цена товара «{product['name']}» изменена: {old_price} → {price} {SYMBOL}.",
            product["id"],
        )

    if action == "delete":
        if not matches:
            return _result(False, action, f"Товар «{name}» не найден")
        product = matches[0]
        if not product["active"]:
            return _result(
                True,
                action,
                f"Товар «{product['name']}» уже снят с продажи.",
                product["id"],
            )
        with db:
            db.execute("update products set active=0 where id=?", (product["id"],))
        return _result(
            True,
            action,
            f"Товар «{product['name']}» снят с продажи.",
            product["id"],
        )

    return _result(False, action, "Неизвестное действие")


def _cleanup_pending() -> None:
    cutoff = time.time() - AI_PENDING_TTL
    for key, item in list(_pending.items()):
        if item["created"] < cutoff:
            _pending.pop(key, None)


def create_pending(parsed: dict, *, source: str, user_id: int | None = None, text: str = "") -> str:
    """Сохраняет разобранную команду до подтверждения и возвращает её id."""
    _cleanup_pending()
    pending_id = uuid.uuid4().hex[:12]
    _pending[pending_id] = {
        "parsed": parsed,
        "source": source,
        "user_id": user_id,
        "text": text,
        "created": time.time(),
    }
    return pending_id


def get_pending(pending_id: str) -> dict | None:
    _cleanup_pending()
    return _pending.get(pending_id)


def pop_pending(pending_id: str) -> dict | None:
    _cleanup_pending()
    return _pending.pop(pending_id, None)


def cancel_pending(pending_id: str) -> bool:
    _cleanup_pending()
    return _pending.pop(pending_id, None) is not None
