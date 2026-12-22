"""AI-ассистент: разбор админских команд и изменения каталога.

Модель возвращает строгий JSON по схеме ListingProfile. Разбор и применение
разделены: сначала команда показывается админу на подтверждение, и только
после подтверждения вызывается apply_command().
"""

import asyncio
import json
import re
import threading
import time
import uuid
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.pool import NullPool

from ..infrastructure import database, metrics, state, storage
from ..infrastructure.config import (
    AI_PENDING_TTL,
    OLLAMA_CONNECT_TIMEOUT,
    OLLAMA_HOST,
    OLLAMA_MODEL,
    OLLAMA_POOL_SIZE,
    OLLAMA_TIMEOUT,
    SYMBOL,
)
from ..infrastructure.logging_setup import get_logger
from ..infrastructure.models import Product, Service

logger = get_logger(__name__)

try:
    import ollama
except ImportError:  # пакет не установлен — сообщим об этом при разборе
    ollama = None

try:
    import pymorphy3

    _morph = pymorphy3.MorphAnalyzer()
except Exception:  # пакет/словари недоступны — остаётся грубый стемминг
    _morph = None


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
        max_length=64,
        description=(
            "Категория на русском языке с маленькой буквы, например "
            "«красота и уход»; «другое», если непонятно"
        ),
    )
    name: str = Field(
        max_length=120,
        description=(
            "Название товара или услуги: в нижнем регистре, без кавычек и лишних "
            "пробелов; бренды и латиницу сохраняй как в тексте; пустая строка, "
            "если название не определено"
        ),
    )
    price: int = Field(
        ge=0,
        le=10_000_000,
        description="Цена в рублях (целое число); 0, если цена не указана",
    )
    image_action: Literal["set", "delete", "none"] = Field(
        default="none",
        description=(
            "Действие с изображением товара: set (добавить/заменить фото), "
            "delete (удалить фото), none (с изображением ничего не делать)"
        ),
    )


SYSTEM_PROMPT = """Ты парсер объявлений. Определи параметры из текста:
- action:
  * delete: если есть слова "удали", "убери", "сними с продажи" (главный приоритет!)
  * publish: если нужно "выложить", "продать", "добавить", "разместить"
  * update: если нужно "изменить цену", "обновить", "поменять"
  * unknown: если действие непонятно
- item_type: product (физический товар), service (услуга, работа), unknown
- category: категория на русском с маленькой буквы (если не указана — определи сам, иначе "другое")
- name: название товара или услуги
- price: цена в рублях (целое число, при удалении всегда 0)
- image_action: действие с картинкой товара:
  * set: «добавь/загрузи/замени/обнови фото или картинку товара»
  * delete: «удали/убери фото или картинку товара»
  * none: обычная команда без работы с изображением

Правила выбора name:
- если в каталоге ниже есть подходящая позиция — используй её точное название и категорию;
- название в нижнем регистре, без кавычек и лишних пробелов;
- бренды и латиницу сохраняй как в тексте: «крем Beaty», «гель L'Oreal»;
- если в названии есть «+» или «&», заменяй их на «с» или «и»: «маникюр+покрытие» → «маникюр с покрытием»;
- если подходящей позиции в каталоге нет — придумай короткое название сам.

Примеры:
Текст: "Выложи крем, название Beaty за 700 рублей" -> {"action": "publish", "item_type": "product", "category": "красота и уход", "name": "крем Beaty", "price": 700}
Текст: "Добавь услугу маникюр с покрытием за 2000" -> {"action": "publish", "item_type": "service", "category": "красота и здоровье", "name": "маникюр с покрытием", "price": 2000}
Текст: "Удали маникюр с покрытием из категории красота и здоровье" -> {"action": "delete", "item_type": "service", "category": "красота и здоровье", "name": "маникюр с покрытием", "price": 0}
Текст: "Сними с продажи кабель" -> {"action": "delete", "item_type": "product", "category": "электроника", "name": "кабель", "price": 0}
Текст: "Поменяй цену на ремонт ноутбуков на 1500" -> {"action": "update", "item_type": "service", "category": "ремонт и обслуживание", "name": "ремонт ноутбуков", "price": 1500}
Текст: "Подними цену на маникюр до 2500" -> {"action": "update", "item_type": "service", "category": "красота и здоровье", "name": "маникюр", "price": 2500}
Текст: "Убери из каталога массаж" -> {"action": "delete", "item_type": "service", "category": "красота и здоровье", "name": "массаж", "price": 0}
Текст: "Опубликуй крем для рук за 450" -> {"action": "publish", "item_type": "product", "category": "красота и уход", "name": "крем для рук", "price": 450}
Текст: "Поставь цену 990 на гель для душа" -> {"action": "update", "item_type": "product", "category": "красота и уход", "name": "гель для душа", "price": 990}
Текст: "Добавь фото к крему Beaty" -> {"action": "update", "item_type": "product", "category": "красота и уход", "name": "крем Beaty", "price": 0, "image_action": "set"}
Текст: "Замени картинку у шампуня Balance" -> {"action": "update", "item_type": "product", "category": "волосы", "name": "шампунь Balance", "price": 0, "image_action": "set"}
Текст: "Удали фото у крема Beaty" -> {"action": "update", "item_type": "product", "category": "красота и уход", "name": "крем Beaty", "price": 0, "image_action": "delete"}

Если команда про картинку товара, используй action "update" и price 0 (если не меняется цена). Картинки бывают только у товаров (item_type "product"), не у услуг.
"""

# Сколько активных позиций каталога показывать модели в промпте.
CATALOG_PROMPT_LIMIT = 50

ACTION_LABELS = {
    "publish": "Добавить / выложить",
    "delete": "Снять с продажи",
    "update": "Изменить цену",
    "unknown": "Действие не распознано",
}

IMAGE_ACTION_LABELS = {
    "set": "Добавить / заменить изображение",
    "delete": "Удалить изображение",
}


def command_label(parsed: dict) -> str:
    """Человекочитаемое название действия с учётом работы с картинкой."""
    if not isinstance(parsed, dict):
        return ""
    action = parsed.get("action")
    label = ACTION_LABELS.get(action, str(action or ""))
    image_action = parsed.get("image_action") or "none"
    if image_action == "set":
        if action == "update" and int(parsed.get("price") or 0) > 0:
            return "Изменить цену и изображение"
        if action == "publish":
            return "Опубликовать с изображением"
        return IMAGE_ACTION_LABELS["set"]
    if image_action == "delete":
        return IMAGE_ACTION_LABELS["delete"]
    return label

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

# Общий пул HTTP-соединений к Ollama: клиент создаётся один раз на процесс
# и переиспользуется из рабочих потоков (httpx.Client потокобезопасен).
_ollama_clients: dict[tuple, tuple[object, object]] = {}
_ollama_lock = threading.Lock()


def _safe_close_client(client) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _get_ollama_client(timeout: float | None = None):
    """Возвращает общий клиент Ollama с пулом соединений и таймаутами."""
    if ollama is None:
        raise AiUnavailable(
            "Не установлен пакет ollama. Выполните: pip install -r requirements.txt"
        )
    total = OLLAMA_TIMEOUT if timeout is None else float(timeout)
    connect = (
        min(OLLAMA_CONNECT_TIMEOUT, total)
        if total > 0
        else OLLAMA_CONNECT_TIMEOUT
    )
    key = (OLLAMA_HOST, round(total, 3), OLLAMA_POOL_SIZE)
    with _ollama_lock:
        entry = _ollama_clients.get(key)
        if entry is not None and entry[0] is ollama:
            return entry[1]
        client = ollama.Client(
            host=OLLAMA_HOST or None,
            timeout=httpx.Timeout(total, connect=connect),
            limits=httpx.Limits(
                max_connections=max(1, OLLAMA_POOL_SIZE),
                max_keepalive_connections=max(1, OLLAMA_POOL_SIZE // 2),
            ),
        )
        _ollama_clients[key] = (ollama, client)
    if entry is not None:
        _safe_close_client(entry[1])
    return client


def close_ollama() -> None:
    """Закрывает пул соединений Ollama при остановке процесса."""
    with _ollama_lock:
        clients = [client for _, client in _ollama_clients.values()]
        _ollama_clients.clear()
    for client in clients:
        _safe_close_client(client)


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


async def _active_catalog_rows(session=None) -> list[dict]:
    """Активные товары и услуги для промпта: [{'kind','name','category'}]."""

    async def load(active_session):
        products = (
            await active_session.execute(
                select(Product.name, Product.category).where(Product.active == 1)
            )
        ).all()
        services = (
            await active_session.execute(
                select(Service.name, Service.category).where(Service.active == 1)
            )
        ).all()
        rows = [
            {"kind": "товар", "name": name, "category": category}
            for name, category in products
        ]
        rows += [
            {"kind": "услуга", "name": name, "category": category}
            for name, category in services
        ]
        return rows

    if session is not None:
        return await load(session)
    async with database.async_session() as own_session:
        return await load(own_session)


def _format_catalog_context(rows: list[dict], query: str, limit: int) -> str:
    total = len(rows)
    if total == 0:
        return "Каталог пуст."

    if total > limit:
        query_tokens = _tokens(query) if query else set()
        relevant = []
        if query_tokens:
            for row in rows:
                overlap = len(query_tokens & _tokens(row["name"]))
                if overlap:
                    relevant.append((overlap, row))
        if relevant:
            relevant.sort(key=lambda item: (-item[0], item[1]["name"].casefold()))
            rows = [row for _, row in relevant[:limit]]
        else:
            categories = sorted({row["category"] or "другое" for row in rows})
            return (
                f"В каталоге {total} активных позиций, показываю только категории: "
                f"{', '.join(categories)}. "
                "Если подходящее название не очевидно — придумай короткое сам."
            )

    lines = [
        f"- {row['name']} ({row['kind']}, категория: {row['category'] or 'другое'})"
        for row in sorted(rows, key=lambda row: row["name"].casefold())
    ]
    if len(lines) < total:
        head = f"Подходящие активные позиции каталога ({len(lines)} из {total}):"
    else:
        head = f"Активные позиции каталога ({total}):"
    return head + "\n" + "\n".join(lines)


async def _catalog_context(
    query: str = "", limit: int = CATALOG_PROMPT_LIMIT, *, session=None
) -> str:
    """Короткий снимок активного каталога для промпта модели.

    Если позиций больше лимита, отбираем релевантные запросу по токенам;
    если и таких нет — сообщаем только категории, чтобы не раздувать промпт.
    """
    rows = await _active_catalog_rows(session)
    return _format_catalog_context(rows, query, limit)


async def build_system_prompt(query: str = "", *, session=None) -> str:
    return SYSTEM_PROMPT + "\n" + await _catalog_context(query, session=session)


_build_system_prompt = build_system_prompt


def _sanitize_profile_data(data: dict) -> dict:
    """Мягко приводит ответ модели к схеме перед повторной проверкой."""
    cleaned = dict(data)

    for key in ("action", "item_type"):
        value = cleaned.get(key)
        if isinstance(value, str):
            cleaned[key] = value.strip().lower()

    category = cleaned.get("category")
    if not isinstance(category, str) or not category.strip():
        category = "другое"
    cleaned["category"] = " ".join(category.split())[:64]

    name = cleaned.get("name")
    if not isinstance(name, str):
        name = ""
    cleaned["name"] = " ".join(name.split())[:120]

    price = cleaned.get("price")
    try:
        if isinstance(price, bool) or price is None:
            price = 0 if price is None else int(price)
        else:
            price = int(float(str(price).replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        price = 0
    cleaned["price"] = max(0, min(price, 10_000_000))

    image_action = cleaned.get("image_action")
    if isinstance(image_action, str):
        image_action = image_action.strip().lower()
    if image_action not in ("set", "delete", "none"):
        image_action = "none"
    cleaned["image_action"] = image_action
    return cleaned


def _dump_profile(model: ListingProfile) -> dict:
    """Сериализует профиль, не добавляя служебные значения по умолчанию."""
    return model.model_dump(exclude_defaults=True)


def _validate_profile(raw: str) -> dict:
    try:
        return _dump_profile(ListingProfile.model_validate_json(raw))
    except (ValidationError, ValueError) as first_exc:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            raise AiParseError(
                f"Нейросеть вернула некорректный JSON: {_short_error(first_exc)}"
            ) from first_exc
        if isinstance(data, dict):
            try:
                return _dump_profile(
                    ListingProfile.model_validate(_sanitize_profile_data(data))
                )
            except ValidationError:
                pass
        raise AiParseError(
            f"Нейросеть вернула некорректный JSON: {_short_error(first_exc)}"
        ) from first_exc


def _record_ai_parse(
    ok: bool,
    started: float,
    *,
    model_name: str | None = None,
    parsed: dict | None = None,
    error: Exception | None = None,
) -> float:
    duration = time.perf_counter() - started
    metrics.observe_ai_parse(ok, duration)
    if ok and parsed is not None:
        logger.info(
            "ai_command_parsed",
            model=model_name or OLLAMA_MODEL,
            action=parsed.get("action"),
            item_type=parsed.get("item_type"),
            duration_ms=round(duration * 1000, 2),
        )
    else:
        logger.warning(
            "ai_command_parse_failed",
            model=model_name or OLLAMA_MODEL,
            error=str(error) if error else "неизвестная ошибка",
            duration_ms=round(duration * 1000, 2),
        )
    return duration


def parse_command(
    text: str, model: str | None = None, system_prompt: str | None = None
) -> dict:
    """Разбирает текст команды моделью Ollama и возвращает dict по схеме.

    system_prompt можно передать заранее (например, собранный в основном потоке
    перед вызовом в рабочем потоке), иначе он собирается здесь.
    """
    text = " ".join((text or "").split())
    if not text:
        raise AiParseError("Пустой текст команды")
    if len(text) > 1000:
        raise AiParseError("Команда слишком длинная (максимум 1000 символов)")
    if ollama is None:
        raise AiUnavailable(
            "Не установлен пакет ollama. Выполните: pip install -r requirements.txt"
        )

    if system_prompt is None:
        system_prompt = _build_prompt_sync(text)
    model_name = model or OLLAMA_MODEL
    started = time.perf_counter()
    try:
        client = _get_ollama_client()
        response = client.chat(
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
            format=ListingProfile.model_json_schema(),
            options={"temperature": 0},
        )
        parsed = _validate_profile(response.message.content)
    except AiUnavailable as exc:
        _record_ai_parse(False, started, model_name=model_name, error=exc)
        raise
    except AiParseError as exc:
        _record_ai_parse(False, started, model_name=model_name, error=exc)
        raise
    except Exception as exc:
        wrapped = _wrap_ollama_error(exc)
        _record_ai_parse(False, started, model_name=model_name, error=wrapped)
        raise wrapped from exc

    _record_ai_parse(True, started, model_name=model_name, parsed=parsed)
    return parsed


def _build_prompt_sync(text: str) -> str:
    """Промпт с каталогом для синхронного вызова parse_command без system_prompt.

    Использует отдельный движок NullPool и свой event loop, чтобы не смешивать
    соединения asyncpg с циклом основного приложения. Приложение всегда
    передаёт system_prompt, собранный заранее через await build_system_prompt().
    """

    async def build() -> str:
        own = database.make_engine(poolclass=NullPool)
        try:
            factory = async_sessionmaker(own, expire_on_commit=False)
            async with database.async_session(factory) as session:
                return await build_system_prompt(text, session=session)
        finally:
            await own.dispose()

    return asyncio.run(build())


def check_ollama() -> dict:
    """Быстрая проверка доступности Ollama и нужной модели для health-check."""
    if ollama is None:
        return {"ok": False, "detail": "пакет ollama не установлен"}
    try:
        client = _get_ollama_client(timeout=min(OLLAMA_TIMEOUT, 10))
        models = [item.model for item in client.list().models]
    except AiUnavailable as exc:
        return {"ok": False, "detail": str(exc)}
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


@lru_cache(maxsize=4096)
def _lemma(word: str) -> str:
    """Лемма слова через pymorphy3; без пакета — грубый стемминг."""
    if _morph is None:
        return _stem(word)
    try:
        return _morph.parse(word)[0].normal_form.replace("ё", "е")
    except Exception:
        return _stem(word)


def _tokens(value: str) -> set[str]:
    return {
        _lemma(word)
        for word in _normalize_text(value).split()
        if word not in _STOPWORDS
    }


def _match_score(requested: str, candidate: str) -> int:
    """Оценивает похожесть названий по шкале 0..100.

    100 — точное совпадение, 95 — те же слова в другом порядке
    («маникюр с покрытием» и «маникюр + покрытие»), 90 — все слова одного
    названия входят в другое, 60..89 — частичное совпадение слов или
    опечатки (символьная похожесть).
    """
    left, right = _normalize_text(requested), _normalize_text(candidate)
    if not left or not right:
        return 0
    if left == right:
        return 100

    # 1. Токенный сигнал (слова в нормальной форме).
    token_score = 0
    left_tokens, right_tokens = _tokens(requested), _tokens(candidate)
    if left_tokens and right_tokens:
        if left_tokens == right_tokens:
            token_score = 95
        elif left_tokens <= right_tokens or right_tokens <= left_tokens:
            token_score = 90
        else:
            common = left_tokens & right_tokens
            if common:
                ratio = len(common) / min(len(left_tokens), len(right_tokens))
                if ratio >= 0.5:
                    token_score = 50 + int(ratio * 40)

    # 2. Символьный сигнал — ловит опечатки вроде «маникбр» / «маникюр».
    seq = SequenceMatcher(None, left, right).ratio()
    char_score = int(seq * 85) if seq >= 0.75 else 0

    return max(token_score, char_score)


def _same_name(left: str, right: str) -> bool:
    return _normalize_text(left) == _normalize_text(right)


def _match_note(requested: str, actual: str) -> str:
    if _same_name(requested, actual):
        return ""
    return f" Название сопоставлено с «{actual}»."


# Небольшой бонус к оценке за совпадение категории (только для активных позиций):
# категория уточняет выбор, но не перекрывает заметно лучшее совпадение названия.
CATEGORY_BONUS = 5
# Минимальная похожесть для показа кандидатов в подсказках.
CANDIDATE_THRESHOLD = 40


def _row_bonus(row, category: str) -> int:
    cat = _normalize_category(category)
    if cat == "другое" or not row["active"]:
        return 0
    return CATEGORY_BONUS if _normalize_category(row["category"] or "") == cat else 0


_MODELS = {"product": Product, "service": Service}


def _table(item_type: str) -> str:
    return "products" if item_type == "product" else "services"


def _model(kind: str):
    return Product if kind == "product" else Service


async def _load_rows(session, kind: str, *, ordered: bool = False) -> list[dict]:
    """Читает таблицу каталога как список dict-строк (ключи — имена колонок)."""
    model = _model(kind)
    stmt = select(model.__table__)
    if ordered:
        stmt = stmt.order_by(model.active.desc(), model.id)
    return [dict(row) for row in (await session.execute(stmt)).mappings().all()]


async def _scored_matches(
    item_type: str, name: str, category: str = "", *, session=None
) -> list:
    """Все позиции выше порога похожести: (kind, raw_score, total_score, row)."""
    types = ["product", "service"] if item_type == "unknown" else [item_type]

    async def compute(active_session):
        scored = []
        for kind in types:
            if kind not in ("product", "service"):
                continue
            rows = await _load_rows(active_session, kind, ordered=True)
            for row in rows:
                raw = _match_score(name, row["name"])
                if raw < MATCH_THRESHOLD:
                    continue
                total = raw + _row_bonus(row, category)
                scored.append((kind, raw, total, row))
        return scored

    if session is not None:
        return await compute(session)
    async with database.async_session() as own_session:
        return await compute(own_session)


def _top_tied(items: list) -> list[tuple[str, object]]:
    """Лучшие по итоговой оценке, затем по сырой похожести; активные в приоритете."""
    best_total = max(item[2] for item in items)
    top = [item for item in items if item[2] == best_total]
    best_raw = max(item[1] for item in top)
    top = [item for item in top if item[1] == best_raw]
    active = [item for item in top if item[3]["active"]]
    return [(kind, row) for kind, _, _, row in (active or top)]


def _select_matches(scored: list) -> list[tuple[str, object]]:
    if not scored:
        return []
    exact = [item for item in scored if item[1] >= 100]
    if exact:
        active = [item for item in exact if item[3]["active"]]
        if active:
            return _top_tied(active)
        # Точное название снято с продажи. Если есть активный почти-дубль
        # («Маникюр + покрытие» и «маникюр с покрытием»), обновляем его,
        # чтобы не плодить одинаковые позиции.
        near = [
            item
            for item in scored
            if item[1] >= NEAR_DUPLICATE and item[3]["active"]
        ]
        return _top_tied(near or exact)
    return _top_tied(scored)


async def _find_rows(table: str, name: str, category: str = "", *, session=None) -> list:
    """Ищет товары/услуги по названию с учётом опечаток и другого порядка слов.

    Сравнение названий идёт в Python, поэтому регистр кириллицы не зависит
    от правил collation конкретной СУБД.
    """
    kind = "product" if table == "products" else "service"
    scored = [
        item
        for item in await _scored_matches(kind, name, category, session=session)
        if item[0] == kind
    ]
    return [row for _, row in _select_matches(scored)]


async def _find_listings(
    item_type: str, name: str, category: str = "", *, session=None
) -> list[tuple[str, object]]:
    """Лучшие совпадения по товарам/услугам; категория — уточняющий бонус."""
    scored = await _scored_matches(item_type, name, category, session=session)
    return _select_matches(scored)


async def find_candidates(
    item_type: str, name: str, category: str = "", top: int = 3, *, session=None
) -> list[dict]:
    """Возвращает лучших кандидатов каталога для подсказок админу."""
    name = _normalize_name(name)
    if not name or top <= 0:
        return []
    types = ["product", "service"] if item_type not in ("product", "service") else [item_type]
    cat = _normalize_category(category)

    async def compute(active_session):
        scored = []
        for kind in types:
            rows = await _load_rows(active_session, kind)
            for row in rows:
                raw = _match_score(name, row["name"])
                if raw < CANDIDATE_THRESHOLD:
                    continue
                bonus = 0
                if (
                    cat != "другое"
                    and row["active"]
                    and _normalize_category(row["category"] or "") == cat
                ):
                    bonus = CATEGORY_BONUS
                scored.append((raw + bonus, raw, row["active"], kind, row))
        scored.sort(key=lambda item: (-item[0], -item[1], not item[2], item[4]["id"]))
        return [
            {
                "id": row["id"],
                "kind": kind,
                "name": row["name"],
                "category": row["category"] or "другое",
                "price": row["price"],
                "active": bool(row["active"]),
                "score": raw,
            }
            for _, raw, active, kind, row in scored[:top]
        ]

    if session is not None:
        return await compute(session)
    async with database.async_session() as own_session:
        return await compute(own_session)


async def analyze_command(parsed: dict, *, session=None) -> dict:
    """Добавляет к разобранной команде кандидатов, уверенность и can_apply."""
    if not isinstance(parsed, dict):
        return {"candidates": [], "confidence": 0, "can_apply": False}
    action = parsed.get("action")
    image_action = parsed.get("image_action") or "none"
    if image_action not in ("set", "delete"):
        image_action = "none"
    if image_action != "none" and action == "unknown" and parsed.get("name"):
        # Команда только про изображение: применяем как изменение позиции.
        action = "update"
    item_type = parsed.get("item_type")
    if item_type not in TYPE_LABELS:
        item_type = "unknown"
    name = _normalize_name(parsed.get("name", ""))
    candidates = await find_candidates(
        item_type, name, parsed.get("category", ""), session=session
    )
    confidence = candidates[0]["score"] if candidates else 0
    if action not in ACTION_LABELS or action == "unknown" or not name:
        can_apply = False
    elif image_action != "none" and item_type == "service":
        # Картинки хранятся только у товаров.
        can_apply = False
    elif action in ("delete", "update"):
        can_apply = confidence >= MATCH_THRESHOLD
    else:  # publish: можно и новую позицию создать
        can_apply = True
    return {
        "candidates": candidates,
        "confidence": confidence,
        "can_apply": can_apply,
    }


async def with_candidate(
    parsed: dict, kind: str, candidate_id, *, session=None
) -> dict:
    """Подставляет в команду выбранного админом кандидата из каталога."""
    if kind not in ("product", "service"):
        raise AiError("Некорректный тип кандидата")
    try:
        candidate_id = int(candidate_id)
    except (TypeError, ValueError):
        raise AiError("Некорректный номер кандидата") from None
    model = _model(kind)

    async def load(active_session):
        return (
            await active_session.execute(
                select(model.__table__).where(model.id == candidate_id)
            )
        ).mappings().first()

    if session is not None:
        row = await load(session)
    else:
        async with database.async_session() as own_session:
            row = await load(own_session)
    if not row:
        raise AiError("Кандидат не найден")
    updated = dict(parsed)
    updated["item_type"] = kind
    updated["name"] = row["name"]
    updated["category"] = row["category"] or "другое"
    return updated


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


async def apply_command(
    parsed: dict,
    *,
    image_key: str | None = None,
    image_content_type: str | None = None,
    session=None,
) -> dict:
    """Применяет подтверждённую команду, записывая метрику и лог результата."""
    started = time.perf_counter()
    try:
        result = await _apply_command_impl(
            parsed,
            image_key=image_key,
            image_content_type=image_content_type,
            session=session,
        )
    except Exception as exc:
        metrics.observe_ai_apply("unknown", False)
        logger.exception("ai_command_apply_failed", error=str(exc))
        raise
    ok = bool(result.get("ok"))
    action = result.get("action") or "unknown"
    metrics.observe_ai_apply(action, ok)
    logger.info(
        "ai_command_applied",
        action=action,
        item_type=result.get("item_type"),
        ok=ok,
        item_id=result.get("item_id"),
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
    )
    return result


async def store_image_temp(data: bytes) -> tuple[str, str]:
    """Проверяет изображение и загружает временный объект для AI-заявки.

    Возвращает ``(ключ_в_S3, content_type)``. Ошибки валидации — ValueError
    (``ImageTooLarge``/``ImageValidationError``), ошибки S3 — ``StorageError``.
    """
    content_type, ext = storage.validate_image_bytes(data)
    key = storage.make_key("pending", ext)
    await storage.upload_image(key, data, content_type)
    return key, content_type


def image_key_consumed(parsed: dict, result: dict) -> bool:
    """Стал ли временный ключ картинки картинкой товара после применения."""
    if not isinstance(parsed, dict) or not isinstance(result, dict):
        return False
    if not result.get("ok"):
        return False
    if (parsed.get("image_action") or "none") != "set":
        return False
    action = parsed.get("action")
    if action == "unknown" and parsed.get("name"):
        action = "update"
    return action in ("publish", "update")


async def _apply_command_impl(
    parsed: dict,
    *,
    image_key: str | None = None,
    image_content_type: str | None = None,
    session=None,
) -> dict:
    """Применяет подтверждённую команду к каталогу товаров и услуг."""
    if not isinstance(parsed, dict):
        return _result(False, "unknown", "Некорректные данные команды")

    action = parsed.get("action")
    if action not in ACTION_LABELS:
        action = "unknown"
    image_action = parsed.get("image_action") or "none"
    if image_action not in ("set", "delete"):
        image_action = "none"
    item_type = parsed.get("item_type")
    if item_type not in TYPE_LABELS:
        item_type = "unknown"
    name = _normalize_name(parsed.get("name", ""))
    category = _normalize_category(parsed.get("category", ""))
    if image_action != "none" and action == "unknown" and name:
        action = "update"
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
    if image_action == "set" and not image_key:
        return _result(
            False,
            action,
            "К команде не приложено изображение.",
            item_type=item_type,
            category=category,
        )

    cleanup_keys: list[str] = []

    async def run(active_session):
        return await _apply_in_session(
            active_session,
            action,
            item_type,
            name,
            category,
            price,
            image_action=image_action,
            image_key=image_key,
            cleanup_keys=cleanup_keys,
        )

    if session is not None:
        result = await run(session)
    else:
        async with database.async_session() as own_session:
            result = await run(own_session)
    for old_key in cleanup_keys:
        await storage.delete_image_quiet(old_key)
    return result


async def _apply_in_session(
    session,
    action: str,
    item_type: str,
    name: str,
    category: str,
    price: int,
    *,
    image_action: str = "none",
    image_key: str | None = None,
    cleanup_keys: list[str] | None = None,
) -> dict:
    # Сериализует одновременные изменения каталога через AI-ассистента.
    if cleanup_keys is None:
        cleanup_keys = []
    await database.lock_key(session, "ai-catalog")
    matches = await _find_listings(item_type, name, category, session=session)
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
            if image_action != "none" and found_type != "product":
                return _result(
                    False,
                    action,
                    "Изображения есть только у товаров, а не у услуг.",
                    item_type=found_type,
                    category=row["category"] or "другое",
                    item_id=row["id"],
                )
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
            model = _model(found_type)
            values: dict = {"price": price, "active": 1, "category": new_category}
            old_key = row.get("image_key") if found_type == "product" else None
            image_note = ""
            if image_action == "set":
                values["image_key"] = image_key
                if old_key and old_key != image_key:
                    cleanup_keys.append(old_key)
                image_note = (
                    " Изображение заменено."
                    if old_key
                    else " Изображение добавлено."
                )
            elif image_action == "delete" and found_type == "product":
                if old_key:
                    values["image_key"] = None
                    cleanup_keys.append(old_key)
                    image_note = " Изображение удалено."
                else:
                    image_note = " Изображения у товара уже нет."
            await session.execute(
                update(model)
                .where(model.id == row["id"])
                .values(**values)
            )
            if found_type == "product":
                message = (
                    f"Товар «{row['name']}» снова в продаже, "
                    f"категория «{new_category}», цена {price} {SYMBOL}."
                    f"{note}{image_note}"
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
            has_new_image = image_action == "set"
            product = Product(
                name=name,
                category=category,
                price=price,
                old_price=None,
                emoji="🛍️",
                description="",
                sale=None,
                image_key=image_key if has_new_image else None,
                active=1,
            )
            session.add(product)
            await session.flush()
            message = (
                f"Товар «{name}» добавлен в категорию «{category}»: "
                f"{price} {SYMBOL}."
            )
            if has_new_image:
                message += " Изображение добавлено."
            return _result(
                True,
                action,
                message,
                item_type="product",
                category=category,
                item_id=product.id,
            )

        if image_action != "none":
            return _result(
                False,
                action,
                "Изображения есть только у товаров, а не у услуг.",
                item_type="service",
                category=category,
            )

        service = Service(
            name=name,
            duration=DEFAULT_SERVICE_DURATION,
            price=price,
            category=category,
            active=1,
        )
        session.add(service)
        await session.flush()
        return _result(
            True,
            action,
            f"Услуга «{name}» добавлена в категорию «{category}»: "
            f"{price} {SYMBOL} ({DEFAULT_SERVICE_DURATION} мин).",
            item_type="service",
            category=category,
            item_id=service.id,
        )

    if action == "update":
        image_only = price <= 0
        if image_only and image_action == "none":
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
        if image_action != "none" and found_type != "product":
            return _result(
                False,
                action,
                "Изображения есть только у товаров, а не у услуг.",
                item_type=found_type,
                category=old_category,
                item_id=row["id"],
            )
        model = _model(found_type)
        values: dict = {}
        if not image_only:
            values["price"] = price
            values["category"] = new_category
        old_key = row.get("image_key") if found_type == "product" else None
        if image_action == "set":
            values["image_key"] = image_key
        elif image_action == "delete" and found_type == "product":
            values["image_key"] = None
        if values:
            await session.execute(
                update(model)
                .where(model.id == row["id"])
                .values(**values)
            )
        if old_key and image_action in ("set", "delete") and old_key != image_key:
            cleanup_keys.append(old_key)

        parts: list[str] = []
        if not image_only:
            parts.append(
                f"Цена {_type_genitive(found_type)} «{row['name']}» изменена: "
                f"{old_price} → {price} {SYMBOL}."
                f"{_match_note(name, row['name'])}"
            )
            if new_category != old_category:
                parts.append(
                    f"Категория: «{old_category}» → «{new_category}»."
                )
        if image_action == "set":
            parts.append(
                f"Изображение товара «{row['name']}» заменено."
                if old_key
                else f"Изображение товара «{row['name']}» добавлено."
            )
        elif image_action == "delete":
            parts.append(
                f"Изображение товара «{row['name']}» удалено."
                if old_key
                else f"У товара «{row['name']}» уже нет изображения."
            )
        message = " ".join(parts)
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
        model = _model(found_type)
        await session.execute(
            update(model).where(model.id == row["id"]).values(active=0)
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


async def create_pending(
    parsed: dict,
    *,
    source: str,
    user_id: int | None = None,
    text: str = "",
    image_key: str | None = None,
    image_content_type: str | None = None,
) -> str:
    """Сохраняет разобранную команду в Redis до подтверждения и возвращает её id.

    TTL задаёт ``AI_PENDING_TTL``: по истечении срока заявка исчезает сама.
    """
    pending_id = uuid.uuid4().hex[:12]
    payload = {
        "parsed": parsed,
        "source": source,
        "user_id": user_id,
        "text": text,
        "created": time.time(),
    }
    if image_key:
        payload["image_key"] = image_key
        payload["image_content_type"] = image_content_type or ""
    await state.get_state_store().set_json(
        state.pending_key(pending_id), payload, AI_PENDING_TTL
    )
    return pending_id


async def get_pending(pending_id: str) -> dict | None:
    if not isinstance(pending_id, str) or not pending_id:
        return None
    return await state.get_state_store().get_json(state.pending_key(pending_id))


async def pop_pending(pending_id: str) -> dict | None:
    """Атомарно читает и удаляет заявку: подтвердить её сможет только один обработчик."""
    if not isinstance(pending_id, str) or not pending_id:
        return None
    return await state.get_state_store().pop_json(state.pending_key(pending_id))


async def cancel_pending(pending_id: str) -> bool:
    if not isinstance(pending_id, str) or not pending_id:
        return False
    return await state.get_state_store().delete(state.pending_key(pending_id))
