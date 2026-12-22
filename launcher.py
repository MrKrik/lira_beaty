"""Графическая панель запуска приложения и компонентов по отдельности (Tkinter).

Запуск: python launcher.py  (или двойной клик по start_gui.bat в Windows).
"""

from __future__ import annotations

import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent

# Палитра в духе веб-админ-панели.
BG = "#f5efea"
CARD = "#fffdfb"
BORDER = "#e6d9d0"
TEXT = "#2f2926"
MUTED = "#8a7d75"
ACCENT = "#b26b55"
ACCENT_HOVER = "#9c5844"
ACCENT_SOFT = "#f4e3dc"
GREEN = "#2f8f5b"
GREEN_BG = "#e5f3ea"
AMBER = "#b77a22"
AMBER_BG = "#fbf0db"
DANGER = "#b84c40"
DANGER_BG = "#f7e3df"
DANGER_HOVER = "#efd1cc"
LOG_BG = "#241f1d"
LOG_FG = "#ece4dd"

FONT = "Segoe UI" if os.name == "nt" else "Helvetica"
MONO_FONT = "Consolas" if os.name == "nt" else "Courier"

BUTTON_COLORS = {
    "primary": (ACCENT, "#ffffff", ACCENT_HOVER),
    "ghost": ("#f1e9e3", TEXT, "#e7dcd4"),
    "danger": (DANGER_BG, DANGER, DANGER_HOVER),
    "link": (CARD, ACCENT, "#f6ece7"),
}

STATE_STYLES = {
    "stopped": ("● Остановлено", "#f1eae5", MUTED),
    "starting": ("● Запуск…", AMBER_BG, AMBER),
    "running": ("● Работает", GREEN_BG, GREEN),
    "error": ("● Ошибка", DANGER_BG, DANGER),
}


@dataclass(frozen=True)
class SettingField:
    key: str
    label: str
    group: str
    hint: str = ""
    secret: bool = False
    default: str = ""


SETTINGS_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "PORT", "Порт API (PORT)", "Подключение и порты",
        "Порт Mini App API и /admin (1–65535).", default="8080",
    ),
    SettingField(
        "API_BASE_URL", "Адрес API (API_BASE_URL)", "Подключение и порты",
        "Адрес API, доступный из браузера (http:// или https://).",
    ),
    SettingField(
        "ADMIN_PORT", "Порт админки (ADMIN_PORT)", "Подключение и порты",
        "Порт отдельного запуска админ-панели; не должен совпадать с PORT.",
    ),
    SettingField(
        "CORS_ALLOWED_ORIGINS", "CORS origins", "Подключение и порты",
        "Origins frontend через запятую.",
        default="http://localhost:5500",
    ),
    SettingField(
        "BOT_TOKEN", "Токен бота (BOT_TOKEN)", "Telegram",
        "Токен от @BotFather; обязателен для запуска.", secret=True,
    ),
    SettingField(
        "WEBAPP_URL", "Адрес Mini App (WEBAPP_URL)", "Telegram",
        "Публичный HTTPS-адрес страницы Mini App.",
    ),
    SettingField(
        "ADMIN_IDS", "ID админов (ADMIN_IDS)", "Telegram",
        "ID администраторов Telegram через запятую; можно оставить пустым.",
    ),
    SettingField(
        "SALON_NAME", "Название салона (SALON_NAME)", "Салон и расписание",
        default="Студия Лира",
    ),
    SettingField(
        "CURRENCY", "Валюта (CURRENCY)", "Салон и расписание",
        "Например, RUB. Если PROVIDER_TOKEN пуст, используется XTR.",
        default="RUB",
    ),
    SettingField(
        "CURRENCY_SYMBOL", "Символ валюты (CURRENCY_SYMBOL)",
        "Салон и расписание", default="₽",
    ),
    SettingField(
        "DAYS_AHEAD", "Горизонт, дней (DAYS_AHEAD)", "Салон и расписание",
        "На сколько дней вперёд показывать слоты (1–365).", default="14",
    ),
    SettingField(
        "OPEN_HOUR", "Час открытия (OPEN_HOUR)", "Салон и расписание",
        "Целое число от 0 до 23.", default="10",
    ),
    SettingField(
        "CLOSE_HOUR", "Час закрытия (CLOSE_HOUR)", "Салон и расписание",
        "Целое число от 0 до 23, больше OPEN_HOUR.", default="20",
    ),
    SettingField(
        "HOLD_SECONDS", "Удержание брони, сек (HOLD_SECONDS)",
        "Салон и расписание", "Сколько секунд бронь pending занимает слот.",
        default="900",
    ),
    SettingField(
        "PROVIDER_TOKEN", "Токен провайдера (PROVIDER_TOKEN)", "Оплата",
        "Пусто — оплата через Telegram Stars (XTR).", secret=True,
    ),
    SettingField(
        "ADMIN_PASSWORD", "Пароль админки (ADMIN_PASSWORD)", "Админ-панель",
        "Пусто — админ-панель отключена.", secret=True,
    ),
    SettingField(
        "ADMIN_SECRET", "Секрет cookie (ADMIN_SECRET)", "Админ-панель",
        "Пусто — используется BOT_TOKEN.", secret=True,
    ),
    SettingField(
        "ADMIN_SESSION_TTL", "Сессия админки, сек (ADMIN_SESSION_TTL)",
        "Админ-панель", "Время жизни сессии админ-панели.",
        default="43200",
    ),
    SettingField(
        "OLLAMA_MODEL", "Модель (OLLAMA_MODEL)", "AI-ассистент (Ollama)",
        "Например, qwen2.5:1.5b.", default="qwen2.5:1.5b",
    ),
    SettingField(
        "OLLAMA_HOST", "Адрес Ollama (OLLAMA_HOST)", "AI-ассистент (Ollama)",
        "Пусто — http://localhost:11434.",
    ),
    SettingField(
        "OLLAMA_TIMEOUT", "Таймаут, сек (OLLAMA_TIMEOUT)",
        "AI-ассистент (Ollama)", "Число от 0.1 до 600.", default="60",
    ),
    SettingField(
        "OLLAMA_CONNECT_TIMEOUT",
        "Таймаут подключения, сек (OLLAMA_CONNECT_TIMEOUT)",
        "AI-ассистент (Ollama)", "Число от 0.1 до 60.", default="5",
    ),
    SettingField(
        "OLLAMA_POOL_SIZE", "Пул соединений (OLLAMA_POOL_SIZE)",
        "AI-ассистент (Ollama)", "Целое от 1 до 100.", default="10",
    ),
    SettingField(
        "AI_PENDING_TTL", "Ожидание подтверждения, сек (AI_PENDING_TTL)",
        "AI-ассистент (Ollama)",
        "Сколько секунд ждать подтверждения AI-команды.", default="600",
    ),
    SettingField(
        "REDIS_URL", "Подключение к Redis (REDIS_URL)", "Состояние (Redis)",
        "redis://localhost:6379/0; пусто — состояние в памяти процесса "
        "(не разделяется между экземплярами).",
        secret=True,
        default="redis://localhost:6379/0",
    ),
    SettingField(
        "REDIS_TIMEOUT", "Таймаут Redis, сек (REDIS_TIMEOUT)",
        "Состояние (Redis)", "Число от 0.1 до 60.", default="2",
    ),
    SettingField(
        "LOG_LEVEL", "Уровень логов (LOG_LEVEL)",
        "Логирование и мониторинг",
        "DEBUG, INFO, WARNING, ERROR или CRITICAL.", default="INFO",
    ),
    SettingField(
        "LOG_FORMAT", "Формат логов (LOG_FORMAT)",
        "Логирование и мониторинг",
        "json — машиночитаемые строки (по умолчанию), console — для разработки.",
        default="json",
    ),
    SettingField(
        "METRICS_HOST", "Адрес метрик (METRICS_HOST)",
        "Логирование и мониторинг",
        "Интерфейс служебного сервера /metrics и /health; "
        "127.0.0.1 — только локально, 0.0.0.0 — для Docker-сети/PaaS.",
        default="127.0.0.1",
    ),
    SettingField(
        "METRICS_PORT", "Порт метрик (METRICS_PORT)",
        "Логирование и мониторинг",
        "Порт служебного сервера /metrics и /health; 0 или пусто — не запускать. "
        "Не должен совпадать с PORT и ADMIN_PORT.",
        default="9090",
    ),
    SettingField(
        "OBSERVABILITY_TOKEN", "Токен метрик (OBSERVABILITY_TOKEN)",
        "Логирование и мониторинг",
        "Bearer-токен для /metrics и /health служебного сервера; "
        "пусто — без проверки (безопасно только на loopback).",
        secret=True,
    ),
    SettingField(
        "DATABASE_URL", "Подключение к БД (DATABASE_URL)", "База данных",
        "PostgreSQL: postgresql+asyncpg://ПОЛЬЗОВАТЕЛЬ:ПАРОЛЬ@ХОСТ:ПОРТ/ИМЯ_БАЗЫ",
        secret=True,
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/lira_beauty",
    ),
    SettingField(
        "S3_ENDPOINT", "Адрес S3 (S3_ENDPOINT)", "Хранилище картинок (S3/MinIO)",
        "http://127.0.0.1:9000 для MinIO из docker-compose; "
        "пусто — загрузка картинок отключена.",
        default="http://127.0.0.1:9000",
    ),
    SettingField(
        "S3_ACCESS_KEY", "Ключ доступа (S3_ACCESS_KEY)",
        "Хранилище картинок (S3/MinIO)",
        "MINIO_ROOT_USER из docker-compose.", secret=True, default="minioadmin",
    ),
    SettingField(
        "S3_SECRET_KEY", "Секретный ключ (S3_SECRET_KEY)",
        "Хранилище картинок (S3/MinIO)",
        "MINIO_ROOT_PASSWORD из docker-compose.", secret=True, default="minioadmin",
    ),
    SettingField(
        "S3_BUCKET", "Бакет (S3_BUCKET)", "Хранилище картинок (S3/MinIO)",
        "Создаётся автоматически при первой загрузке.", default="lira-beauty",
    ),
    SettingField(
        "S3_REGION", "Регион (S3_REGION)", "Хранилище картинок (S3/MinIO)",
        "Для MinIO обычно us-east-1.", default="us-east-1",
    ),
    SettingField(
        "S3_TIMEOUT", "Таймаут S3, сек (S3_TIMEOUT)",
        "Хранилище картинок (S3/MinIO)", "Число от 0.1 до 60.", default="5",
    ),
    SettingField(
        "MAX_PRODUCT_IMAGE_BYTES",
        "Лимит размера картинки, байт (MAX_PRODUCT_IMAGE_BYTES)",
        "Хранилище картинок (S3/MinIO)",
        "Целое от 1024 до 52428800 (по умолчанию 5 МБ).", default="5242880",
    ),
)
SETTINGS_GROUPS: tuple[str, ...] = tuple(
    dict.fromkeys(field.group for field in SETTINGS_FIELDS)
)
SETTING_KEYS: tuple[str, ...] = tuple(field.key for field in SETTINGS_FIELDS)


@dataclass(frozen=True)
class ComponentSpec:
    key: str
    title: str
    short: str
    script: str
    description: str
    port_key: str | None = None


COMPONENTS: dict[str, ComponentSpec] = {
    "main": ComponentSpec(
        key="main",
        title="Всё приложение",
        short="Всё",
        script="bot.py",
        description=(
            "Mini App API, веб-админ-панель и Telegram-бот в одном процессе. "
            "Обычно достаточно этой кнопки."
        ),
        port_key="port",
    ),
    "api": ComponentSpec(
        key="api",
        title="Веб-сервер",
        short="API",
        script="api_server.py",
        description=(
            "HTTP API Mini App, статика и /admin на порту PORT. "
            "Без Telegram-polling; бота можно запустить отдельно."
        ),
        port_key="port",
    ),
    "bot": ComponentSpec(
        key="bot",
        title="Telegram-бот",
        short="Бот",
        script="bot_only.py",
        description=(
            "Только polling: команды, оплата, уведомления и AI-ассистент. "
            "Для Mini App нужен также веб-сервер."
        ),
        port_key=None,
    ),
    "admin": ComponentSpec(
        key="admin",
        title="Админ-панель отдельно",
        short="Админка",
        script="admin_server.py",
        description=(
            "Только /admin и /admin/api/* на порту ADMIN_PORT (по умолчанию PORT+1). "
            "Без Mini App API и polling."
        ),
        port_key="admin_port",
    ),
}


def _parse_dotenv_value(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == '"':
            inner = re.sub(r'\\(["\\])', r"\1", inner)
        return inner
    # Inline-комментарий в значении без кавычек начинается с пробела + #.
    value = re.split(r"\s+#", value, maxsplit=1)[0]
    return value.strip()


def read_dotenv(path: Path) -> dict[str, str]:
    """Простое чтение .env для подписей и ссылок (без импорта config)."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            values[key] = _parse_dotenv_value(value)
    return values


def format_dotenv_value(value: str) -> str:
    """Кодирует значение для .env, добавляя кавычки только при необходимости."""
    value = str(value)
    if "\n" in value or "\r" in value:
        raise ValueError("Значение настройки не должно содержать перевод строки")
    if value == "":
        return ""
    if re.search(r"[\s#\"'\\]", value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _dotenv_assignment_key(line: str) -> tuple[str, str, str] | None:
    """→ (отступ, export-префикс, ключ) для строки KEY=VALUE, иначе None."""
    stripped = line.lstrip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    indent = line[: len(line) - len(stripped)]
    export = ""
    if stripped.startswith("export "):
        export = "export "
        stripped = stripped[7:].lstrip()
    key = stripped.split("=", 1)[0].strip()
    if not key:
        return None
    return indent, export, key


def write_dotenv(
    path: Path,
    updates: dict[str, str],
    template: Path | None = None,
) -> None:
    """Обновляет значения в .env, сохраняя комментарии, порядок и прочие ключи.

    Если файла ещё нет, за основу берётся template (например, .env.example);
    отсутствующие в файле ключи дописываются в конец.
    """
    path = Path(path)
    if path.is_file():
        text = path.read_bytes().decode("utf-8-sig")
    elif template is not None and Path(template).is_file():
        text = Path(template).read_bytes().decode("utf-8-sig")
    else:
        text = ""
    newline = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    replaced: set[str] = set()
    for raw in text.splitlines():
        parsed = _dotenv_assignment_key(raw)
        if parsed is not None and parsed[2] in updates:
            key = parsed[2]
            indent, export, _ = parsed
            encoded = format_dotenv_value(updates[key])
            out.append(f"{indent}{export}{key}={encoded}")
            replaced.add(key)
        else:
            out.append(raw)
    remaining = [key for key in updates if key not in replaced]
    if remaining:
        if out and out[-1].strip():
            out.append("")
        for key in remaining:
            out.append(f"{key}={format_dotenv_value(updates[key])}")
    payload = newline.join(out)
    if out:
        payload += newline
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(payload.encode("utf-8"))
    tmp.replace(path)


def _setting_defaults(dotenv: dict[str, str]) -> dict[str, str]:
    defaults = {field.key: field.default for field in SETTINGS_FIELDS}
    try:
        port = int(dotenv.get("PORT", "8080"))
    except (TypeError, ValueError):
        port = 8080
    if not 1 <= port <= 65535:
        port = 8080
    defaults["PORT"] = "8080"
    defaults["ADMIN_PORT"] = str(port + 1 if port < 65535 else 8081)
    defaults["API_BASE_URL"] = f"http://localhost:{port}"
    return defaults


def load_settings_form(root: Path = ROOT) -> dict[str, str]:
    """Значения для формы настроек: .env, иначе .env.example, иначе дефолты."""
    root = Path(root)
    env_path = root / ".env"
    example_path = root / ".env.example"
    source = env_path if env_path.is_file() else example_path
    raw = read_dotenv(source) if source.is_file() else {}
    defaults = _setting_defaults(raw)
    return {
        field.key: raw.get(field.key, defaults[field.key])
        for field in SETTINGS_FIELDS
    }


def normalize_database_url(value: str) -> str:
    """Приводит postgres:// и postgresql:// к строке с драйвером asyncpg."""
    url = (value or "").strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    return url


def validate_database_url(result: dict[str, str], errors: list[str]) -> None:
    """Проверяет DATABASE_URL и нормализует префикс под asyncpg."""
    key = "DATABASE_URL"
    url = normalize_database_url(result.get(key, ""))
    result[key] = url
    if not url:
        errors.append(f"{key}: обязательное поле")
        return
    if not url.startswith("postgresql+asyncpg://"):
        errors.append(
            f"{key}: укажите строку подключения PostgreSQL "
            "(postgresql+asyncpg://ПОЛЬЗОВАТЕЛЬ:ПАРОЛЬ@ХОСТ:ПОРТ/ИМЯ_БАЗЫ)"
        )
        return
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        errors.append(f"{key}: некорректный адрес или порт в строке подключения")
        return
    if not parsed.hostname or not parsed.username or not parsed.path.strip("/"):
        errors.append(
            f"{key}: нужен формат "
            "postgresql+asyncpg://ПОЛЬЗОВАТЕЛЬ:ПАРОЛЬ@ХОСТ:ПОРТ/ИМЯ_БАЗЫ"
        )


def validate_redis_url(result: dict[str, str], errors: list[str]) -> None:
    """Проверяет REDIS_URL (пусто допустимо — тогда состояние в памяти)."""
    key = "REDIS_URL"
    url = result.get(key, "")
    if not url:
        return
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        errors.append(f"{key}: некорректный адрес или порт в строке подключения")
        return
    if parsed.scheme not in ("redis", "rediss", "unix"):
        errors.append(
            f"{key}: укажите строку подключения Redis (redis://localhost:6379/0)"
        )
        return
    if parsed.scheme in ("redis", "rediss") and not parsed.hostname:
        errors.append(f"{key}: нужен формат redis://ХОСТ:ПОРТ/НОМЕР_БАЗЫ")


def validate_settings(values: dict[str, str]) -> dict[str, str]:
    """Проверяет и нормализует значения формы. При ошибках бросает ValueError."""
    result: dict[str, str] = {}
    errors: list[str] = []
    for field in SETTINGS_FIELDS:
        raw_value = values.get(field.key, "")
        text = "" if raw_value is None else str(raw_value)
        if "\n" in text or "\r" in text:
            errors.append(f"{field.key}: значение не должно содержать перевод строки")
        result[field.key] = text.strip()

    def require(key: str) -> None:
        if not result[key]:
            errors.append(f"{key}: обязательное поле")

    def integer(key: str, minimum: int, maximum: int) -> bool:
        raw_value = result[key]
        if not raw_value:
            errors.append(f"{key}: обязательное поле")
            return False
        try:
            number = int(raw_value)
        except ValueError:
            errors.append(
                f"{key}: ожидается целое число от {minimum} до {maximum}"
            )
            return False
        if not minimum <= number <= maximum:
            errors.append(
                f"{key}: допустимо целое число от {minimum} до {maximum}"
            )
            return False
        result[key] = str(number)
        return True

    def url(key: str, *, required: bool) -> None:
        value = result[key]
        if not value:
            if required:
                errors.append(f"{key}: обязательное поле")
            return
        if not re.match(r"^https?://[^\s]+$", value):
            errors.append(
                f"{key}: укажите адрес, начинающийся с http:// или https://"
            )

    def number(key: str, minimum: float, maximum: float) -> None:
        raw_value = result[key]
        if not raw_value:
            errors.append(f"{key}: обязательное поле")
            return
        try:
            parsed = float(raw_value)
        except ValueError:
            errors.append(
                f"{key}: ожидается число от {minimum:g} до {maximum:g}"
            )
            return
        if not math.isfinite(parsed) or not minimum <= parsed <= maximum:
            errors.append(
                f"{key}: допустимо число от {minimum:g} до {maximum:g}"
            )
            return
        result[key] = f"{parsed:g}"

    require("BOT_TOKEN")
    url("WEBAPP_URL", required=True)
    port_ok = integer("PORT", 1, 65535)
    url("API_BASE_URL", required=True)
    admin_port_ok = integer("ADMIN_PORT", 1, 65535)
    if port_ok and admin_port_ok and result["PORT"] == result["ADMIN_PORT"]:
        errors.append("ADMIN_PORT: не должен совпадать с PORT")

    require("SALON_NAME")
    if result["CURRENCY"]:
        result["CURRENCY"] = result["CURRENCY"].upper()
    else:
        errors.append("CURRENCY: обязательное поле")
    require("CURRENCY_SYMBOL")
    integer("DAYS_AHEAD", 1, 365)
    open_ok = integer("OPEN_HOUR", 0, 23)
    close_ok = integer("CLOSE_HOUR", 0, 23)
    if open_ok and close_ok and int(result["CLOSE_HOUR"]) <= int(result["OPEN_HOUR"]):
        errors.append("CLOSE_HOUR: должен быть больше OPEN_HOUR")
    integer("HOLD_SECONDS", 0, 86400)
    integer("ADMIN_SESSION_TTL", 1, 2592000)

    admin_ids = result["ADMIN_IDS"]
    if admin_ids:
        parsed_ids: list[str] = []
        ids_ok = True
        for part in admin_ids.split(","):
            candidate = part.strip()
            if not candidate:
                ids_ok = False
                break
            try:
                number_id = int(candidate)
            except ValueError:
                ids_ok = False
                break
            if number_id <= 0:
                ids_ok = False
                break
            parsed_ids.append(str(number_id))
        if ids_ok:
            result["ADMIN_IDS"] = ",".join(parsed_ids)
        else:
            errors.append("ADMIN_IDS: укажите числовые ID через запятую")

    require("OLLAMA_MODEL")
    url("OLLAMA_HOST", required=False)
    number("OLLAMA_TIMEOUT", 0.1, 600)
    number("OLLAMA_CONNECT_TIMEOUT", 0.1, 60)
    integer("OLLAMA_POOL_SIZE", 1, 100)
    integer("AI_PENDING_TTL", 1, 86400)
    validate_redis_url(result, errors)
    number("REDIS_TIMEOUT", 0.1, 60)
    log_level = result["LOG_LEVEL"].upper()
    if log_level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        result["LOG_LEVEL"] = log_level
    else:
        errors.append(
            "LOG_LEVEL: допустимо DEBUG, INFO, WARNING, ERROR или CRITICAL"
        )
    log_format = result["LOG_FORMAT"].lower()
    if log_format in ("json", "console"):
        result["LOG_FORMAT"] = log_format
    else:
        errors.append("LOG_FORMAT: допустимо json или console")
    metrics_host = result["METRICS_HOST"]
    if not metrics_host:
        result["METRICS_HOST"] = "127.0.0.1"
    elif not re.fullmatch(r"[A-Za-z0-9._:-]+", metrics_host):
        errors.append(
            "METRICS_HOST: укажите IP-адрес или имя хоста без пробелов "
            "(например, 127.0.0.1)"
        )
    raw_metrics_port = result["METRICS_PORT"]
    metrics_port = 0
    if not raw_metrics_port:
        result["METRICS_PORT"] = "0"
    else:
        try:
            metrics_port = int(raw_metrics_port)
        except ValueError:
            metrics_port = -1
        if 0 <= metrics_port <= 65535:
            result["METRICS_PORT"] = str(metrics_port)
        else:
            errors.append(
                "METRICS_PORT: допустимо 0 (отключено) или целое число от 1 до 65535"
            )
            metrics_port = 0
    if metrics_port > 0:
        if port_ok and result["PORT"] == str(metrics_port):
            errors.append("METRICS_PORT: не должен совпадать с PORT")
        if admin_port_ok and result["ADMIN_PORT"] == str(metrics_port):
            errors.append("METRICS_PORT: не должен совпадать с ADMIN_PORT")
    validate_database_url(result, errors)

    url("S3_ENDPOINT", required=False)
    s3_endpoint = result["S3_ENDPOINT"].rstrip("/")
    result["S3_ENDPOINT"] = s3_endpoint
    if s3_endpoint and re.match(r"^https?://[^\s]+$", s3_endpoint):
        try:
            parsed_s3 = urlsplit(s3_endpoint)
            _ = parsed_s3.port
        except ValueError:
            errors.append("S3_ENDPOINT: некорректный адрес или порт")
        else:
            if not parsed_s3.hostname:
                errors.append("S3_ENDPOINT: нужен адрес вида http://ХОСТ:ПОРТ")
        if not result["S3_ACCESS_KEY"]:
            errors.append(
                "S3_ACCESS_KEY: обязательное поле при заданном S3_ENDPOINT"
            )
        if not result["S3_SECRET_KEY"]:
            errors.append(
                "S3_SECRET_KEY: обязательное поле при заданном S3_ENDPOINT"
            )
    if not result["S3_BUCKET"]:
        result["S3_BUCKET"] = "lira-beauty"
    if not result["S3_REGION"]:
        result["S3_REGION"] = "us-east-1"
    number("S3_TIMEOUT", 0.1, 60)
    integer("MAX_PRODUCT_IMAGE_BYTES", 1024, 52428800)

    if errors:
        raise ValueError("Проверьте настройки:\n• " + "\n• ".join(errors))
    return result


def save_settings(
    root: Path, values: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """Проверяет и сохраняет настройки в .env.

    Возвращает (нормализованные значения, список изменённых ключей).
    Неизвестные ключи и комментарии в .env сохраняются.
    """
    root = Path(root)
    env_path = root / ".env"
    example_path = root / ".env.example"
    initial = load_settings_form(root)
    merged = dict(initial)
    for key in SETTING_KEYS:
        if key in values:
            merged[key] = values[key]
    normalized = validate_settings(merged)
    template = None
    if env_path.is_file():
        updates = {
            key: normalized[key]
            for key in SETTING_KEYS
            if normalized[key] != initial[key]
        }
        must_write = bool(updates)
    else:
        example_path_exists = example_path.is_file()
        template = example_path if example_path_exists else None
        if example_path_exists:
            # Создаём .env из шаблона: меняем только отличающиеся значения,
            # остальные строки и комментарии берём из .env.example.
            updates = {
                key: normalized[key]
                for key in SETTING_KEYS
                if normalized[key] != initial[key]
            }
        else:
            updates = dict(normalized)
        must_write = True
    if must_write:
        write_dotenv(env_path, updates, template)
    return normalized, [key for key in SETTING_KEYS if key in updates]


def read_settings(root: Path = ROOT) -> dict:
    """Настройки для отображения портов и ссылок; не падает без .env."""
    dotenv = read_dotenv(root / ".env")

    def get(key: str, default: str = "") -> str:
        return os.environ.get(key) or dotenv.get(key) or default

    try:
        port = int(get("PORT", "8080"))
    except ValueError:
        port = 8080
    try:
        admin_port = int(get("ADMIN_PORT", str(port + 1)))
    except ValueError:
        admin_port = port + 1
    # Пустое значение METRICS_PORT (в .env или окружении) отключает сервер,
    # поэтому в отличие от остальных ключей не заменяем его значением по умолчанию.
    if "METRICS_PORT" in os.environ:
        raw_metrics_port = os.environ["METRICS_PORT"]
    elif "METRICS_PORT" in dotenv:
        raw_metrics_port = dotenv["METRICS_PORT"]
    else:
        raw_metrics_port = "9090"
    try:
        metrics_port = int(raw_metrics_port.strip() or "0")
    except ValueError:
        metrics_port = 0
    if not 0 <= metrics_port <= 65535:
        metrics_port = 0
    return {
        "port": port,
        "admin_port": admin_port,
        "metrics_host": get("METRICS_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "metrics_port": metrics_port,
        "api_base_url": get("API_BASE_URL", f"http://localhost:{port}").rstrip("/"),
        "webapp_url": get("WEBAPP_URL", "").rstrip("/"),
        "ollama_model": get("OLLAMA_MODEL", "qwen2.5:1.5b"),
        "dotenv": dotenv,
    }


def resolve_python(root: Path = ROOT) -> str:
    """Ищет интерпретатор проекта (.venv), иначе возвращает текущий Python."""
    if os.name == "nt":
        candidates = [
            root / ".venv" / "Scripts" / "python.exe",
            root / ".venv" / "bin" / "python",
        ]
    else:
        candidates = [
            root / ".venv" / "bin" / "python",
            root / ".venv" / "Scripts" / "python.exe",
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


class ProcessManager:
    """Запускает скрипты компонентов и собирает их вывод в очередь."""

    def __init__(self, root_dir: Path = ROOT, python: str | None = None):
        self.root_dir = Path(root_dir)
        self.python = python or resolve_python(self.root_dir)
        self.processes: dict[str, subprocess.Popen] = {}
        self.states: dict[str, str] = {}
        self.queue: "queue.Queue[tuple]" = queue.Queue()

    def command_for(self, key: str) -> list[str]:
        spec = COMPONENTS[key]
        return [self.python, "-u", str(self.root_dir / spec.script)]

    def state(self, key: str) -> str:
        return self.states.get(key, "stopped")

    def is_running(self, key: str) -> bool:
        proc = self.processes.get(key)
        return proc is not None and proc.poll() is None

    def start(self, key: str) -> bool:
        if self.is_running(key):
            return True
        cmd = self.command_for(key)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.states[key] = "starting"
        self.queue.put(("event", key, "starting", None, " ".join(cmd)))
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.root_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=flags,
            )
        except OSError as exc:
            self.states[key] = "error"
            self.queue.put(("line", key, f"Не удалось запустить: {exc}"))
            self.queue.put(("event", key, "error", None, ""))
            return False
        self.processes[key] = proc
        self.states[key] = "running"
        self.queue.put(("event", key, "running", proc.pid, ""))
        threading.Thread(
            target=self._reader, args=(key, proc), daemon=True
        ).start()
        return True

    def _reader(self, key: str, proc: subprocess.Popen) -> None:
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    self.queue.put(("line", key, line.rstrip("\r\n")))
        except Exception as exc:  # поток чтения не должен ронять GUI
            self.queue.put(("line", key, f"Ошибка чтения вывода: {exc}"))
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass

    def stop(self, key: str, timeout: float = 5.0) -> bool:
        proc = self.processes.pop(key, None)
        if proc is None:
            return False
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        self.states[key] = "stopped"
        self.queue.put(("event", key, "stopped", None, ""))
        return True

    def stop_all(self) -> list[str]:
        stopped: list[str] = []
        for key in list(self.processes):
            if self.stop(key):
                stopped.append(key)
        return stopped

    def poll(self) -> list[tuple[str, str, int]]:
        """Проверяет завершившиеся процессы и возвращает (key, state, code)."""
        events: list[tuple[str, str, int]] = []
        for key, proc in list(self.processes.items()):
            code = proc.poll()
            if code is None:
                continue
            del self.processes[key]
            state = "stopped" if code == 0 else "error"
            self.states[key] = state
            events.append((key, state, code))
        return events


def make_button(
    parent: tk.Misc,
    text: str,
    command,
    kind: str = "ghost",
    font=None,
    padx: int = 12,
    pady: int = 6,
    **kwargs,
) -> tk.Button:
    bg, fg, hover = BUTTON_COLORS[kind]
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        relief="flat",
        bd=0,
        highlightthickness=0,
        cursor="hand2",
        font=font or (FONT, 10),
        padx=padx,
        pady=pady,
        **kwargs,
    )
    btn._palette = (bg, fg, hover)  # type: ignore[attr-defined]

    def on_enter(_event):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=btn._palette[2])  # type: ignore[attr-defined]

    def on_leave(_event):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=btn._palette[0])  # type: ignore[attr-defined]

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


def style_button(btn: tk.Button, kind: str) -> None:
    bg, fg, hover = BUTTON_COLORS[kind]
    btn._palette = (bg, fg, hover)  # type: ignore[attr-defined]
    btn.configure(bg=bg, fg=fg, activebackground=hover, activeforeground=fg)


class SettingsDialog(tk.Toplevel):
    """Окно редактирования настроек .env."""

    def __init__(self, app: "LauncherApp"):
        super().__init__(app.root)
        self.app = app
        self.root_dir = app.root_dir
        self.env_path = self.root_dir / ".env"
        self._initial = load_settings_form(self.root_dir)
        self.vars: dict[str, tk.StringVar] = {
            field.key: tk.StringVar(value=self._initial[field.key])
            for field in SETTINGS_FIELDS
        }
        self.entries: dict[str, tk.Entry] = {}
        self.secret_entries: list[tk.Entry] = []
        self.show_secrets = tk.BooleanVar(value=False)
        self.canvas: tk.Canvas | None = None

        self.title("Настройки .env")
        self.configure(bg=BG)
        self.geometry("820x720")
        self.minsize(680, 520)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _event: self.close())
        self._build_ui()
        self.lift()

    def _build_ui(self) -> None:
        tk.Frame(self, bg=ACCENT, height=4).pack(fill="x")

        head = tk.Frame(self, bg=CARD)
        head.pack(fill="x")
        head_inner = tk.Frame(head, bg=CARD)
        head_inner.pack(fill="x", padx=16, pady=12)
        title_box = tk.Frame(head_inner, bg=CARD)
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_box,
            text="Настройки .env",
            font=(FONT, 15, "bold"),
            bg=CARD,
            fg=TEXT,
        ).pack(anchor="w")
        if self.env_path.is_file():
            subtitle = f"Файл: {self.env_path}"
        elif (self.root_dir / ".env.example").is_file():
            subtitle = (
                "Файл .env не найден — при сохранении он будет создан "
                "на основе .env.example."
            )
        else:
            subtitle = "Файл .env не найден — при сохранении он будет создан."
        tk.Label(
            title_box,
            text=subtitle,
            font=(FONT, 8),
            bg=CARD,
            fg=MUTED,
            anchor="w",
            justify="left",
        ).pack(anchor="w", pady=(2, 0))
        tk.Checkbutton(
            head_inner,
            text="Показывать секреты",
            variable=self.show_secrets,
            command=self._toggle_secrets,
            bg=CARD,
            fg=TEXT,
            activebackground=CARD,
            activeforeground=TEXT,
            selectcolor=CARD,
            font=(FONT, 9),
            bd=0,
            highlightthickness=0,
        ).pack(side="right", padx=(12, 0))

        footer = tk.Frame(
            self, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        footer.pack(fill="x", side="bottom")
        footer_inner = tk.Frame(footer, bg=CARD)
        footer_inner.pack(fill="x", padx=16, pady=10)
        tk.Label(
            footer_inner,
            text="Изменения вступят в силу после запуска или перезапуска компонентов.",
            font=(FONT, 8),
            bg=CARD,
            fg=MUTED,
        ).pack(side="left")
        make_button(
            footer_inner,
            "Сохранить",
            self.save,
            kind="primary",
            font=(FONT, 10, "bold"),
            padx=18,
            pady=7,
        ).pack(side="right")
        make_button(
            footer_inner,
            "Отмена",
            self.close,
            kind="ghost",
            font=(FONT, 10),
            padx=14,
            pady=7,
        ).pack(side="right", padx=(0, 8))

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            wrap, bg=BG, highlightthickness=0, bd=0
        )
        scroll = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        form = tk.Frame(self.canvas, bg=BG)
        self._form_window = self.canvas.create_window(
            (0, 0), window=form, anchor="nw"
        )
        form.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(
                scrollregion=self.canvas.bbox("all")
            ),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self._form_window, width=e.width),
        )
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

        for group in SETTINGS_GROUPS:
            card = tk.Frame(
                form, bg=CARD, highlightbackground=BORDER, highlightthickness=1
            )
            card.pack(fill="x", padx=16, pady=(12, 0))
            inner = tk.Frame(card, bg=CARD)
            inner.pack(fill="x", padx=14, pady=12)
            tk.Label(
                inner,
                text=group.upper(),
                font=(FONT, 8, "bold"),
                bg=CARD,
                fg=ACCENT,
            ).pack(anchor="w", pady=(0, 4))
            for field in SETTINGS_FIELDS:
                if field.group != group:
                    continue
                row = tk.Frame(inner, bg=CARD)
                row.pack(fill="x")
                row.grid_columnconfigure(0, minsize=235)
                row.grid_columnconfigure(1, weight=1)
                tk.Label(
                    row,
                    text=field.label,
                    font=(FONT, 9),
                    bg=CARD,
                    fg=TEXT,
                    anchor="w",
                    justify="left",
                ).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=3)
                entry = tk.Entry(
                    row,
                    textvariable=self.vars[field.key],
                    font=(FONT, 10),
                    bg="#ffffff",
                    fg=TEXT,
                    insertbackground=TEXT,
                    relief="flat",
                    highlightthickness=1,
                    highlightbackground=BORDER,
                    highlightcolor=ACCENT,
                )
                if field.secret:
                    entry.configure(show="*")
                    self.secret_entries.append(entry)
                entry.grid(row=0, column=1, sticky="ew", ipady=4, pady=2)
                self.entries[field.key] = entry
                if field.hint:
                    tk.Label(
                        row,
                        text=field.hint,
                        font=(FONT, 8),
                        bg=CARD,
                        fg=MUTED,
                        anchor="w",
                        justify="left",
                        wraplength=500,
                    ).grid(row=1, column=1, sticky="w", pady=(0, 4))

    def _toggle_secrets(self) -> None:
        show = "" if self.show_secrets.get() else "*"
        for entry in self.secret_entries:
            entry.configure(show=show)

    def _bind_wheel(self, _event) -> None:
        if self.canvas is not None:
            self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_wheel(self, _event) -> None:
        try:
            self.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass

    def _on_mousewheel(self, event) -> None:
        if self.canvas is None:
            return
        delta = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")

    def save(self) -> None:
        values = {key: var.get() for key, var in self.vars.items()}
        created = not self.env_path.is_file()
        try:
            normalized, changed = save_settings(self.root_dir, values)
        except ValueError as exc:
            messagebox.showerror(
                "Проверьте настройки", str(exc), parent=self
            )
            return
        except OSError as exc:
            messagebox.showerror(
                "Не удалось сохранить",
                f"Не удалось записать .env:\n{exc}",
                parent=self,
            )
            return
        self.close()
        self.app.apply_saved_settings(
            normalized, changed, created=created
        )

    def close(self) -> None:
        self._unbind_wheel(None)
        if self.app.settings_dialog is self:
            self.app.settings_dialog = None
        try:
            self.destroy()
        except tk.TclError:
            pass


class LauncherApp:
    """Окно панели запуска."""

    def __init__(self, root: tk.Tk, root_dir: Path = ROOT):
        self.root = root
        self.root_dir = Path(root_dir)
        self.settings = read_settings(self.root_dir)
        self.manager = ProcessManager(self.root_dir)
        self._closing = False
        self._after_id = None
        self._last_states = {key: "stopped" for key in COMPONENTS}
        self.status_widgets: dict[str, tk.Label] = {}
        self.toggle_buttons: dict[str, tk.Button] = {}
        self.main_toggle_button: tk.Button | None = None
        self.summary_label: tk.Label | None = None
        self.log_text: tk.Text | None = None
        self.main_address_label: tk.Label | None = None
        self.meta_labels: dict[str, tk.Label] = {}
        self.bot_webapp_button: tk.Button | None = None
        self.settings_dialog: SettingsDialog | None = None

        self._configure_window()
        self._build_ui()
        self._refresh_all()
        self._log("system", f"Готово к запуску. Python: {self.manager.python}")
        if not (self.root_dir / ".env").is_file():
            self._log(
                "error",
                "Файл .env не найден — скопируйте .env.example в .env и заполните настройки.",
            )
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._schedule_tick()

    def _configure_window(self) -> None:
        self.root.title("Студия Лира — запуск приложения")
        self.root.configure(bg=BG)
        self.root.geometry("1060x780")
        self.root.minsize(920, 680)

    # ── построение интерфейса ──

    def _build_ui(self) -> None:
        tk.Frame(self.root, bg=ACCENT, height=4).pack(fill="x")
        self._build_header()
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(14, 8))
        self._build_main_card(body)
        tk.Label(
            body,
            text="КОМПОНЕНТЫ ПО ОТДЕЛЬНОСТИ",
            font=(FONT, 8, "bold"),
            bg=BG,
            fg=MUTED,
        ).pack(anchor="w", pady=(16, 6))
        self._build_component_cards(body)
        self._build_log(body)
        self._build_footer()

    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=CARD)
        inner.pack(fill="x", padx=20, pady=12)
        left = tk.Frame(inner, bg=CARD)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(
            left,
            text="Студия Лира",
            font=(FONT, 18, "bold"),
            bg=CARD,
            fg=TEXT,
        ).pack(anchor="w")
        tk.Label(
            left,
            text="Панель запуска приложения и компонентов",
            font=(FONT, 10),
            bg=CARD,
            fg=MUTED,
        ).pack(anchor="w")

        right = tk.Frame(inner, bg=CARD)
        right.pack(side="right")
        self.summary_label = tk.Label(
            right,
            text="Сервисы не запущены",
            font=(FONT, 9, "bold"),
            bg=ACCENT_SOFT,
            fg=ACCENT,
            padx=12,
            pady=6,
        )
        self.summary_label.pack(side="left", padx=(0, 10))
        make_button(
            right,
            "⚙ Настройки",
            self.open_settings,
            kind="primary",
            font=(FONT, 9, "bold"),
            padx=10,
            pady=6,
        ).pack(side="left", padx=3)
        make_button(
            right,
            "Папка проекта",
            lambda: self.open_path(self.root_dir),
            kind="ghost",
            font=(FONT, 9),
            padx=10,
            pady=6,
        ).pack(side="left", padx=3)
        make_button(
            right,
            ".env",
            self.open_env_file,
            kind="ghost",
            font=(FONT, 9),
            padx=10,
            pady=6,
        ).pack(side="left", padx=3)

    def _build_main_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        card.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=16, pady=14)

        info = tk.Frame(inner, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        title_row = tk.Frame(info, bg=CARD)
        title_row.pack(anchor="w")
        tk.Label(
            title_row,
            text=COMPONENTS["main"].title,
            font=(FONT, 13, "bold"),
            bg=CARD,
            fg=TEXT,
        ).pack(side="left")
        badge = tk.Label(
            title_row,
            text="● Остановлено",
            font=(FONT, 9, "bold"),
            bg="#f1eae5",
            fg=MUTED,
            padx=8,
            pady=2,
        )
        badge.pack(side="left", padx=(10, 0))
        self.status_widgets["main"] = badge
        tk.Label(
            info,
            text=COMPONENTS["main"].description,
            font=(FONT, 10),
            bg=CARD,
            fg=MUTED,
            justify="left",
            anchor="w",
            wraplength=600,
        ).pack(anchor="w", pady=(4, 0))
        self.main_address_label = tk.Label(
            info,
            text=self._main_address_text(),
            font=(FONT, 9),
            bg=CARD,
            fg=MUTED,
        )
        self.main_address_label.pack(anchor="w", pady=(5, 0))

        actions = tk.Frame(inner, bg=CARD)
        actions.pack(side="right", padx=(16, 0))
        self.main_toggle_button = make_button(
            actions,
            "▶  Запустить всё приложение",
            self.on_main_toggle,
            kind="primary",
            font=(FONT, 11, "bold"),
            padx=18,
            pady=10,
        )
        self.main_toggle_button.pack(fill="x")
        links = tk.Frame(actions, bg=CARD)
        links.pack(fill="x", pady=(6, 0))
        make_button(
            links,
            "Открыть Mini App",
            lambda: self.open_url(f"http://localhost:{self.settings['port']}/"),
            kind="link",
            font=(FONT, 9),
            padx=8,
            pady=4,
        ).pack(side="left")
        make_button(
            links,
            "Админ-панель",
            lambda: self.open_url(
                f"http://localhost:{self.settings['port']}/admin"
            ),
            kind="link",
            font=(FONT, 9),
            padx=8,
            pady=4,
        ).pack(side="left", padx=(2, 0))

    def _build_component_cards(self, parent: tk.Frame) -> None:
        grid = tk.Frame(parent, bg=BG)
        grid.pack(fill="x")
        for col in range(3):
            grid.grid_columnconfigure(col, weight=1, uniform="component")
        grid.grid_rowconfigure(0, weight=1)

        keys = ["api", "bot", "admin"]
        for col, key in enumerate(keys):
            self._build_component_card(grid, key, col)

    def _build_component_card(
        self, grid: tk.Frame, key: str, col: int
    ) -> None:
        spec = COMPONENTS[key]
        padx = (0, 5) if col == 0 else ((5, 0) if col == 2 else 5)
        card = tk.Frame(
            grid, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        card.grid(row=0, column=col, sticky="nsew", padx=padx)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=14, pady=12)

        head = tk.Frame(inner, bg=CARD)
        head.pack(fill="x")
        tk.Label(
            head,
            text=spec.title,
            font=(FONT, 11, "bold"),
            bg=CARD,
            fg=TEXT,
            anchor="w",
        ).pack(side="left")
        badge = tk.Label(
            head,
            text="● Остановлен",
            font=(FONT, 8, "bold"),
            bg="#f1eae5",
            fg=MUTED,
            padx=7,
            pady=2,
        )
        badge.pack(side="right")
        self.status_widgets[key] = badge

        tk.Label(
            inner,
            text=spec.description,
            font=(FONT, 9),
            bg=CARD,
            fg=MUTED,
            justify="left",
            anchor="w",
            wraplength=250,
        ).pack(fill="x", anchor="w", pady=(6, 6))

        meta_label = tk.Label(
            inner,
            text=self._component_meta_text(key),
            font=(FONT, 8),
            bg=CARD,
            fg=MUTED,
            anchor="w",
        )
        meta_label.pack(fill="x")
        self.meta_labels[key] = meta_label

        actions = tk.Frame(inner, bg=CARD)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        btn = make_button(
            actions,
            "▶ Запустить",
            lambda k=key: self.on_toggle(k),
            kind="primary",
            font=(FONT, 10, "bold"),
        )
        btn.pack(fill="x")
        self.toggle_buttons[key] = btn

        links = tk.Frame(inner, bg=CARD)
        links.pack(side="bottom", fill="x", pady=(4, 0))
        if key == "api":
            make_button(
                links,
                "Mini App",
                lambda: self.open_url(f"http://localhost:{self.settings['port']}/"),
                kind="link",
                font=(FONT, 9),
                padx=6,
                pady=3,
            ).pack(side="left")
            make_button(
                links,
                "Админка",
                lambda: self.open_url(
                    f"http://localhost:{self.settings['port']}/admin"
                ),
                kind="link",
                font=(FONT, 9),
                padx=6,
                pady=3,
            ).pack(side="left", padx=(2, 0))
        elif key == "admin":
            make_button(
                links,
                "Открыть админ-панель",
                lambda: self.open_url(
                    f"http://localhost:{self.settings['admin_port']}/admin"
                ),
                kind="link",
                font=(FONT, 9),
                padx=6,
                pady=3,
            ).pack(side="left")
        elif key == "bot":
            self.bot_webapp_button = make_button(
                links,
                "Открыть Mini App по WEBAPP_URL",
                lambda: self.open_url(self.settings["webapp_url"]),
                kind="link",
                font=(FONT, 9),
                padx=6,
                pady=3,
            )
            if self.settings["webapp_url"]:
                self.bot_webapp_button.pack(side="left", padx=6, pady=3)

    def _build_log(self, parent: tk.Frame) -> None:
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x", pady=(14, 5))
        tk.Label(
            head,
            text="ЖУРНАЛ",
            font=(FONT, 8, "bold"),
            bg=BG,
            fg=MUTED,
        ).pack(side="left")
        make_button(
            head,
            "Очистить",
            self.clear_log,
            kind="ghost",
            font=(FONT, 8),
            padx=9,
            pady=3,
        ).pack(side="right")

        frame = tk.Frame(
            parent, bg=LOG_BG, highlightbackground=BORDER, highlightthickness=1
        )
        frame.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(frame, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(
            frame,
            bg=LOG_BG,
            fg=LOG_FG,
            insertbackground=LOG_FG,
            selectbackground="#5a4a42",
            relief="flat",
            bd=0,
            wrap="word",
            font=(MONO_FONT, 9),
            padx=10,
            pady=8,
            height=10,
            yscrollcommand=scroll.set,
            state="disabled",
        )
        scroll.config(command=self.log_text.yview)
        self.log_text.pack(side="left", fill="both", expand=True)
        tags = {
            "system": "#b9ada4",
            "main": "#f1b8a5",
            "api": "#8fc8e8",
            "bot": "#9ad7ae",
            "admin": "#d4b8ec",
            "error": "#ff9c92",
        }
        for tag, color in tags.items():
            self.log_text.tag_config(tag, foreground=color)

    def _build_footer(self) -> None:
        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill="x", padx=20, pady=(0, 8))
        tk.Label(
            footer,
            text=f"Проект: {self.root_dir}",
            font=(FONT, 8),
            bg=BG,
            fg=MUTED,
            anchor="w",
        ).pack(side="left")
        tk.Label(
            footer,
            text=f"Python: {self.manager.python}",
            font=(FONT, 8),
            bg=BG,
            fg=MUTED,
            anchor="e",
        ).pack(side="right")

    def _main_address_text(self) -> str:
        port = self.settings["port"]
        text = (
            f"Веб: http://localhost:{port}/   ·   "
            f"Админка: http://localhost:{port}/admin"
        )
        metrics_port = self.settings.get("metrics_port", 0)
        if metrics_port:
            host = self.settings.get("metrics_host", "127.0.0.1")
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            text += f"   ·   Метрики: http://{host}:{metrics_port}/metrics"
        return text

    def _component_meta_text(self, key: str) -> str:
        spec = COMPONENTS[key]
        if spec.port_key:
            return f"Порт {self.settings.get(spec.port_key)} · {spec.script}"
        return spec.script

    def _refresh_settings_ui(self) -> None:
        if self.main_address_label is not None:
            self.main_address_label.configure(text=self._main_address_text())
        for key, label in self.meta_labels.items():
            label.configure(text=self._component_meta_text(key))
        button = self.bot_webapp_button
        if button is not None:
            if self.settings.get("webapp_url"):
                if not button.winfo_manager():
                    button.pack(side="left", padx=6, pady=3)
            else:
                button.pack_forget()

    # ── журнал ──

    def _append_log(self, tag: str, text: str) -> None:
        if self.log_text is None:
            return
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n", (tag,))
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 2500:
            self.log_text.delete("1.0", f"{line_count - 2000}.0")
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

    def _log(self, tag: str, text: str) -> None:
        labels = {
            "system": "Система",
            "main": "Всё",
            "api": "API",
            "bot": "Бот",
            "admin": "Админка",
            "error": "Ошибка",
        }
        stamp = time.strftime("%H:%M:%S")
        self._append_log(tag, f"[{stamp}] [{labels.get(tag, tag)}] {text}")

    def clear_log(self) -> None:
        if self.log_text is None:
            return
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ── состояния и действия ──

    def _refresh_all(self) -> None:
        for key in COMPONENTS:
            self._refresh_component(key)
        self._refresh_summary()

    def _refresh_component(self, key: str) -> None:
        state = self.manager.state(key)
        text, bg, fg = STATE_STYLES.get(state, STATE_STYLES["stopped"])
        badge = self.status_widgets.get(key)
        if badge is not None:
            badge.configure(text=text, bg=bg, fg=fg)
        active = state in ("running", "starting")
        if key == "main" and self.main_toggle_button is not None:
            if active:
                self.main_toggle_button.configure(
                    text="■  Остановить всё приложение"
                )
                style_button(self.main_toggle_button, "danger")
            else:
                self.main_toggle_button.configure(
                    text="▶  Запустить всё приложение"
                )
                style_button(self.main_toggle_button, "primary")
        elif key in self.toggle_buttons:
            btn = self.toggle_buttons[key]
            if active:
                btn.configure(text="■ Остановить")
                style_button(btn, "danger")
            else:
                btn.configure(text="▶ Запустить")
                style_button(btn, "primary")

    def _refresh_summary(self) -> None:
        if self.summary_label is None:
            return
        running = [k for k in COMPONENTS if self.manager.is_running(k)]
        if not running:
            text, bg, fg = "Сервисы не запущены", "#f1eae5", MUTED
        elif running == ["main"]:
            text, bg, fg = "Всё приложение запущено", GREEN_BG, GREEN
        elif "main" in running:
            extra = ", ".join(
                COMPONENTS[k].short for k in running if k != "main"
            )
            text = f"Всё приложение + {extra}"
            bg, fg = GREEN_BG, GREEN
        else:
            names = ", ".join(COMPONENTS[k].short for k in running)
            text, bg, fg = f"Запущено: {names}", GREEN_BG, GREEN
        self.summary_label.configure(text=text, bg=bg, fg=fg)

    def _schedule_tick(self) -> None:
        if self._closing:
            return
        self._after_id = self.root.after(150, self._tick)

    def _tick(self) -> None:
        if self._closing:
            return
        changed = False
        try:
            while True:
                item = self.manager.queue.get_nowait()
                if item[0] == "line":
                    _, key, line = item
                    if line:
                        tag = key if key in COMPONENTS else "system"
                        self._append_log(tag, line)
                elif item[0] == "event":
                    _, key, state, pid, extra = item
                    spec = COMPONENTS.get(key)
                    if spec is None:
                        continue
                    if state == "starting":
                        self._log("system", f"Запуск: {spec.title} — {extra}")
                    elif state == "running":
                        self._log("system", f"Запущено: {spec.title} (PID {pid})")
                    elif state == "stopped":
                        self._log("system", f"Остановлено: {spec.title}")
                    elif state == "error" and not extra:
                        self._log("error", f"Ошибка запуска: {spec.title}")
        except queue.Empty:
            pass

        for key, state, code in self.manager.poll():
            self._log(
                "error" if code else "system",
                f"{COMPONENTS[key].title}: процесс завершился с кодом {code}",
            )

        for key in COMPONENTS:
            state = self.manager.state(key)
            if state != self._last_states.get(key):
                self._last_states[key] = state
                self._refresh_component(key)
                changed = True
        if changed:
            self._refresh_summary()
        self._schedule_tick()

    def on_main_toggle(self) -> None:
        if self.manager.is_running("main"):
            self.stop_component("main")
        else:
            self.start_component("main")

    def on_toggle(self, key: str) -> None:
        if self.manager.is_running(key):
            self.stop_component(key)
        else:
            self.start_component(key)

    def stop_component(self, key: str) -> None:
        self.manager.stop(key)

    def start_component(self, key: str) -> None:
        if self.manager.is_running(key):
            return
        if key == "main":
            for other in ("api", "bot"):
                if self.manager.is_running(other):
                    self._log(
                        "system",
                        f"Останавливаю «{COMPONENTS[other].title}»: "
                        "запускается всё приложение.",
                    )
                    self.manager.stop(other)
        elif key in ("api", "bot") and self.manager.is_running("main"):
            if not messagebox.askyesno(
                "Запуск компонента отдельно",
                "Сейчас запущено «Всё приложение» (bot.py).\n\n"
                "Остановить его и запустить этот компонент отдельно?",
                parent=self.root,
            ):
                return
            self._log(
                "system",
                "Останавливаю «Всё приложение» для раздельного запуска.",
            )
            self.manager.stop("main")
        self.manager.start(key)

    # ── ссылки и файлы ──

    def open_url(self, url: str) -> None:
        if not url:
            return
        try:
            webbrowser.open(url)
        except Exception as exc:
            self._log("error", f"Не удалось открыть ссылку {url}: {exc}")

    def open_path(self, path: Path) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            self._log("error", f"Не удалось открыть {path}: {exc}")

    def open_settings(self) -> SettingsDialog:
        dialog = self.settings_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.deiconify()
                    dialog.lift()
                    return dialog
            except tk.TclError:
                pass
            self.settings_dialog = None
        dialog = SettingsDialog(self)
        self.settings_dialog = dialog
        return dialog

    def apply_saved_settings(
        self,
        values: dict[str, str],
        changed: list[str],
        *,
        created: bool = False,
    ) -> None:
        self.settings = read_settings(self.root_dir)
        self._refresh_settings_ui()
        if not changed:
            if created:
                self._log("system", "Файл .env создан, настройки сохранены.")
            else:
                self._log("system", "Настройки .env не изменились.")
            return
        if created:
            self._log(
                "system",
                f"Файл .env создан, сохранено параметров: {len(changed)}.",
            )
        else:
            names = (
                ", ".join(changed)
                if len(changed) <= 8
                else f"{len(changed)} параметров"
            )
            self._log("system", f"Настройки сохранены в .env: {names}.")
        running = [key for key in COMPONENTS if self.manager.is_running(key)]
        if running:
            messagebox.showinfo(
                "Настройки сохранены",
                "Изменения записаны в .env.\n"
                "Чтобы они вступили в силу, перезапустите запущенные компоненты.",
                parent=self.root,
            )

    def open_env_file(self) -> None:
        path = self.root_dir / ".env"
        if not path.is_file():
            self._log(
                "error",
                "Файл .env не найден. Скопируйте .env.example в .env и заполните настройки.",
            )
            messagebox.showwarning(
                "Файл не найден",
                "Файл .env не найден в папке проекта.",
                parent=self.root,
            )
            return
        self.open_path(path)

    def on_close(self) -> None:
        if self.manager.is_running("main") or any(
            self.manager.is_running(key) for key in COMPONENTS
        ):
            if not messagebox.askyesno(
                "Выход",
                "Остановить запущенные компоненты и закрыть панель?",
                parent=self.root,
            ):
                return
        self._closing = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
        self.manager.stop_all()
        self.root.destroy()


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    app = LauncherApp(root)
    try:
        root.mainloop()
    finally:
        app.manager.stop_all()


if __name__ == "__main__":
    main()
