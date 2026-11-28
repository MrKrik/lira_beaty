"""AI-ассистент: разбор админских команд и изменения каталога.

Модель возвращает строгий JSON по схеме ListingProfile. Разбор и применение
разделены: сначала команда показывается админу на подтверждение, и только
после подтверждения вызывается apply_command().
"""

import json
import re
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


class ListingProfile(BaseModel):
    action: Literal["publish", "delete", "update", "unknown"] = Field(
        description=(
            "Действие: publish (выложить/продать/добавить), delete (удалить/снять), "
            "update (изменить цену/обновить), unknown (если действие непонятно)"
        )
    )
    item_type: Literal["product", "service", "unknown"] = Field(
        description=(
            "Тип позиции: product (физический товар, вещь), "
            "service (услуга, работа, сервис), unknown (если непонятно)"
        )
    )
    category: str = Field(
        description=(
            "Категория на русском языке с маленькой буквы, например "
            "«красота и уход»; «другое», если непонятно"
        )
    )
    name: str = Field(
        description="Название товара или услуги; пустая строка, если не определено"
    )
    price: int = Field(description="Цена в рублях; 0, если цена не указана")


SYSTEM_PROMPT = """Ты парсер объявлений. Определи параметры из текста:
- action:
  * delete: если есть слова "удали", "убери", "сними с продажи" (главный приоритет!)
  * publish: если нужно "выложить", "продать", "добавить", "разместить"
  * update: если нужно "изменить цену", "обновить", "поменять"
  * unknown: если действие непонятно
- item_type: product (физический товар), service (услуга, работа), unknown
- category: категория на русском с маленькой буквы (если не указана — определи сам, иначе "другое")
- name: название товара или услуги
- price: цена в рублях (число, при удалении всегда 0)

Примеры:
Текст: "Выложи крем, название Beaty за 700 рублей" -> {"action": "publish", "item_type": "product", "category": "красота и уход", "name": "крем Beaty", "price": 700}
Текст: "Добавь услугу маникюр с покрытием за 2000" -> {"action": "publish", "item_type": "service", "category": "красота и здоровье", "name": "маникюр с покрытием", "price": 2000}
Текст: "Удали маникюр с покрытием из категории красота и здоровье" -> {"action": "delete", "item_type": "service", "category": "красота и здоровье", "name": "маникюр с покрытием", "price": 0}
Текст: "Сними с продажи кабель" -> {"action": "delete", "item_type": "product", "category": "электроника", "name": "кабель", "price": 0}
Текст: "Поменяй цену на ремонт ноутбуков на 1500" -> {"action": "update", "item_type": "service", "category": "ремонт и обслуживание", "name": "ремонт ноутбуков", "price": 1500}
"""

ACTION_LABELS = {
    "publish": "Добавить / выложить",
    "delete": "Снять с продажи",
    "update": "Изменить цену",
    "unknown": "Действие не распознано",
}

TYPE_LABELS = {
    "product": "Товар",
    "service": "Услуга",
    "unknown": "Тип не определён",
}

TYPE_GENITIVE = {
    "product": "товара",
    "service": "услуги",
    "unknown": "позиции",
}

# Длительность новой услуги, созданной через AI (в минутах).
DEFAULT_SERVICE_DURATION = 60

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
            format=ListingProfile.model_json_schema(),
            options={"temperature": 0},
        )
    except Exception as exc:
        raise _wrap_ollama_error(exc) from exc

    try:
        parsed = ListingProfile.model_validate_json(response.message.content)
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


def _normalize_category(category: str) -> str:
    text = " ".join((category or "").split()).strip(" \t\n\"'«»").lower()
    return text or "другое"


_WORD_RE = re.compile(r"[0-9a-zа-я]+")

# Слова, которые не помогают отличить одну позицию каталога от другой.
_STOPWORDS = {
    "с", "со", "и", "для", "в", "во", "на", "по", "из", "от", "до", "под",
    "над", "при", "а", "или", "же", "the", "and", "with", "for", "of",
}

# Окончания для очень грубого стемминга: «покрытие» и «покрытием» → «покрыт».
_ENDINGS = (
    "иями", "ями", "ами", "ией", "иях", "ием", "ого", "его", "ому", "ему",
    "ыми", "ими", "ых", "их", "ая", "ое", "ые", "ие", "ый", "ий", "ой",
    "ей", "ам", "ям", "ах", "ях", "ом", "ем", "ов", "ев", "ия", "ию",
    "ии", "а", "я", "ы", "и", "е", "у", "ю", "о", "ь",
)

# Минимальная похожесть названий, при которой считаем, что позиция найдена.
MATCH_THRESHOLD = 60
# Похожесть «это тот же товар/услуга, просто записан иначе».
NEAR_DUPLICATE = 95


def _normalize_text(value: str) -> str:
    """Приводит название к сравнимому виду: регистр, ё, пунктуация, пробелы."""
    text = (value or "").casefold().replace("ё", "е")
    return " ".join(_WORD_RE.findall(text))


def _stem(word: str) -> str:
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _tokens(value: str) -> set[str]:
    return {
        _stem(word)
        for word in _normalize_text(value).split()
        if word not in _STOPWORDS
    }


def _match_score(requested: str, candidate: str) -> int:
    """Оценивает похожесть названий по шкале 0..100.

    100 — точное совпадение, 95 — те же слова в другом порядке
    («маникюр с покрытием» и «маникюр + покрытие»), 90 — все слова одного
    названия входят в другое, 60..80 — частичное совпадение слов.
    """
    left, right = _normalize_text(requested), _normalize_text(candidate)
    if not left or not right:
        return 0
    if left == right:
        return 100
    left_tokens, right_tokens = _tokens(requested), _tokens(candidate)
    if not left_tokens or not right_tokens:
        return 0
    if left_tokens == right_tokens:
        return 95
    if left_tokens <= right_tokens or right_tokens <= left_tokens:
        return 90
    common = left_tokens & right_tokens
    if common:
        ratio = len(common) / min(len(left_tokens), len(right_tokens))
        if ratio >= 0.66:
            return 60 + int(ratio * 20)
    return 0


def _same_name(left: str, right: str) -> bool:
    return _normalize_text(left) == _normalize_text(right)


def _match_note(requested: str, actual: str) -> str:
    if _same_name(requested, actual):
        return ""
    return f" Название сопоставлено с «{actual}»."


def _find_rows(table: str, name: str) -> list:
    """Ищет товары/услуги по названию с учётом опечаток и другого порядка слов.

    SQLite lower() не работает с кириллицей, поэтому сравнение идёт в Python.
    """
    rows = db.execute(f"select * from {table} order by active desc, id").fetchall()
    scored = []
    for row in rows:
        score = _match_score(name, row["name"])
        if score >= MATCH_THRESHOLD:
            scored.append((score, row))
    if not scored:
        return []

    exact = [row for score, row in scored if score >= 100]
    if exact:
        active = [row for row in exact if row["active"]]
        if active:
            return active
        # Точное название снято с продажи. Если есть активный почти-дубль
        # («Маникюр + покрытие» и «маникюр с покрытием»), обновляем его,
        # чтобы не плодить одинаковые позиции.
        near = [
            row
            for score, row in scored
            if score >= NEAR_DUPLICATE and row["active"]
        ]
        return near or exact

    best = max(score for score, _ in scored)
    candidates = [row for score, row in scored if score == best]
    active = [row for row in candidates if row["active"]]
    return active or candidates


def _find_listings(item_type: str, name: str) -> list[tuple[str, object]]:
    types = ["product", "service"] if item_type == "unknown" else [item_type]
    matches = []
    for kind in types:
        table = "products" if kind == "product" else "services"
        matches.extend((kind, row) for row in _find_rows(table, name))
    return matches


def _filter_by_category(matches: list, category: str) -> list:
    """Категория — уточняющий признак: сужаем выбор, только если есть совпадения."""
    if not category or category == "другое":
        return matches
    narrowed = [
        (kind, row)
        for kind, row in matches
        if (row["category"] or "").strip().casefold() == category
    ]
    return narrowed or matches


def _result(
    ok: bool,
    action: str,
    message: str,
    *,
    item_type: str = "unknown",
    category: str = "",
    item_id: int | None = None,
) -> dict:
    return {
        "ok": ok,
        "action": action,
        "item_type": item_type,
        "category": category,
        "message": message,
        "item_id": item_id,
    }


def _type_label(item_type: str) -> str:
    return TYPE_LABELS.get(item_type, "Позиция")


def _type_genitive(item_type: str) -> str:
    return TYPE_GENITIVE.get(item_type, "позиции")


def _not_found(item_type: str, name: str) -> str:
    if item_type == "product":
        return f"Товар «{name}» не найден"
    if item_type == "service":
        return f"Услуга «{name}» не найдена"
    return f"«{name}» не найден(а)"


def _ambiguous(action: str, matches: list) -> dict:
    names = ", ".join(
        f"{_type_label(kind)} «{row['name']}» ({row['category'] or 'другое'})"
        for kind, row in matches[:5]
    )
    return _result(
        False,
        action,
        f"Найдено несколько вариантов: {names}. Уточните название, тип или категорию.",
    )


def _table(item_type: str) -> str:
    return "products" if item_type == "product" else "services"


def apply_command(parsed: dict) -> dict:
    """Применяет подтверждённую команду к каталогу товаров и услуг."""
    if not isinstance(parsed, dict):
        return _result(False, "unknown", "Некорректные данные команды")

    action = parsed.get("action")
    if action not in ACTION_LABELS:
        action = "unknown"
    item_type = parsed.get("item_type")
    if item_type not in TYPE_LABELS:
        item_type = "unknown"
    name = _normalize_name(parsed.get("name", ""))
    category = _normalize_category(parsed.get("category", ""))
    try:
        price = int(parsed.get("price") or 0)
    except (TypeError, ValueError):
        price = 0

    if action == "unknown" or not name:
        return _result(
            False,
            action,
            "Не удалось определить действие или название товара/услуги.",
            item_type=item_type,
            category=category,
        )

    matches = _filter_by_category(_find_listings(item_type, name), category)
    if len(matches) > 1:
        return _ambiguous(action, matches)
    if item_type == "unknown" and len(matches) == 1:
        item_type = matches[0][0]

    if action == "publish":
        if item_type == "unknown":
            return _result(
                False,
                action,
                "Уточните, это товар или услуга.",
                item_type=item_type,
                category=category,
            )
        if price <= 0:
            return _result(
                False,
                action,
                "Для публикации нужна цена больше 0",
                item_type=item_type,
                category=category,
            )
        if matches:
            found_type, row = matches[0]
            old_category = row["category"] or "другое"
            # Категорию меняем только при точном совпадении названия:
            # иначе похожая позиция могла бы незаметно переехать в другую группу.
            if category != "другое" and (
                _same_name(name, row["name"]) or old_category == "другое"
            ):
                new_category = category
            else:
                new_category = old_category
            note = _match_note(name, row["name"])
            with db:
                db.execute(
                    f"update {_table(found_type)} set price=?, active=1, category=? "
                    "where id=?",
                    (price, new_category, row["id"]),
                )
            if found_type == "product":
                message = (
                    f"Товар «{row['name']}» снова в продаже, "
                    f"категория «{new_category}», цена {price} {SYMBOL}.{note}"
                )
            else:
                message = (
                    f"Услуга «{row['name']}» снова доступна, "
                    f"категория «{new_category}», цена {price} {SYMBOL}.{note}"
                )
            return _result(
                True,
                action,
                message,
                item_type=found_type,
                category=new_category,
                item_id=row["id"],
            )

        if item_type == "product":
            with db:
                cur = db.execute(
                    "insert into products(name,category,price,old_price,emoji,description,sale,active) "
                    "values(?,?,?,?,?,?,?,1)",
                    (name, category, price, None, "🛍️", "Добавлено через AI-ассистент", None),
                )
            return _result(
                True,
                action,
                f"Товар «{name}» добавлен в категорию «{category}»: {price} {SYMBOL}.",
                item_type="product",
                category=category,
                item_id=cur.lastrowid,
            )

        with db:
            cur = db.execute(
                "insert into services(name,duration,price,category,active) "
                "values(?,?,?,?,1)",
                (name, DEFAULT_SERVICE_DURATION, price, category),
            )
        return _result(
            True,
            action,
            f"Услуга «{name}» добавлена в категорию «{category}»: "
            f"{price} {SYMBOL} ({DEFAULT_SERVICE_DURATION} мин).",
            item_type="service",
            category=category,
            item_id=cur.lastrowid,
        )

    if action == "update":
        if price <= 0:
            return _result(
                False,
                action,
                "Для изменения цены нужно значение больше 0",
                item_type=item_type,
                category=category,
            )
        if not matches:
            return _result(
                False,
                action,
                _not_found(item_type, name),
                item_type=item_type,
                category=category,
            )
        found_type, row = matches[0]
        old_price = row["price"]
        old_category = row["category"] or "другое"
        # Как и при публикации, категорию меняем только при точном названии,
        # чтобы приблизительное совпадение не переносило позицию в другую группу.
        if category != "другое" and (
            _same_name(name, row["name"]) or old_category == "другое"
        ):
            new_category = category
        else:
            new_category = old_category
        with db:
            db.execute(
                f"update {_table(found_type)} set price=?, category=? where id=?",
                (price, new_category, row["id"]),
            )
        message = (
            f"Цена {_type_genitive(found_type)} «{row['name']}» изменена: "
            f"{old_price} → {price} {SYMBOL}."
            f"{_match_note(name, row['name'])}"
        )
        if new_category != old_category:
            message += f" Категория: «{old_category}» → «{new_category}»."
        return _result(
            True,
            action,
            message,
            item_type=found_type,
            category=new_category,
            item_id=row["id"],
        )

    if action == "delete":
        if not matches:
            return _result(
                False,
                action,
                _not_found(item_type, name),
                item_type=item_type,
                category=category,
            )
        found_type, row = matches[0]
        note = _match_note(name, row["name"])
        if not row["active"]:
            if found_type == "product":
                message = f"Товар «{row['name']}» уже снят с продажи.{note}"
            else:
                message = f"Услуга «{row['name']}» уже снята с продажи.{note}"
            return _result(
                True,
                action,
                message,
                item_type=found_type,
                category=row["category"] or "другое",
                item_id=row["id"],
            )
        with db:
            db.execute(
                f"update {_table(found_type)} set active=0 where id=?",
                (row["id"],),
            )
        if found_type == "product":
            message = f"Товар «{row['name']}» снят с продажи.{note}"
        else:
            message = f"Услуга «{row['name']}» снята с продажи.{note}"
        return _result(
            True,
            action,
            message,
            item_type=found_type,
            category=row["category"] or "другое",
            item_id=row["id"],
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
