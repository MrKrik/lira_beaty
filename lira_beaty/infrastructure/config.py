"""Настройки приложения, читаемые из .env."""

import os
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()

# Все настройки проекта задаются в .env
TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в .env")

WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
if not WEBAPP_URL:
    raise RuntimeError("Не задан WEBAPP_URL в .env")

PROVIDER_TOKEN = os.getenv("PROVIDER_TOKEN", "").strip()
CURRENCY = os.getenv("CURRENCY", "RUB").upper() if PROVIDER_TOKEN else "XTR"
SYMBOL = os.getenv(
    "CURRENCY_SYMBOL",
    {"RUB": "₽", "EUR": "€", "USD": "$", "XTR": "⭐"}.get(CURRENCY, CURRENCY),
)
ADMINS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
SALON = os.getenv("SALON_NAME", "Студия Лира")
PORT = int(os.getenv("PORT", "8080"))
API_BASE_URL = os.getenv("API_BASE_URL", f"http://localhost:{PORT}").strip().rstrip("/")


def _http_origin(url: str) -> str:
    """Возвращает origin (scheme://host[:port]) для http(s)-адреса."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return ""
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return ""


CORS_ALLOWED_ORIGINS = [
    x.strip().rstrip("/")
    for x in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:5500").split(",")
    if x.strip()
]
# Адреса из WEBAPP_URL и API_BASE_URL разрешаем автоматически: при смене
# туннеля (tuna и т.п.) достаточно обновить эти переменные в .env.
for _public_url in (WEBAPP_URL, API_BASE_URL):
    _origin = _http_origin(_public_url)
    if _origin and _origin not in CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS.append(_origin)

HOLD_SECONDS = int(os.getenv("HOLD_SECONDS", "900"))
OPEN_HOUR = int(os.getenv("OPEN_HOUR", "10"))
CLOSE_HOUR = int(os.getenv("CLOSE_HOUR", "20"))
DAYS_AHEAD = int(os.getenv("DAYS_AHEAD", "14"))


def normalize_database_url(value: str) -> str:
    """Приводит строку подключения PostgreSQL к асинхронному драйверу asyncpg."""
    url = (value or "").strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    return url


# PostgreSQL: строка вида postgresql+asyncpg://user:password@host:port/dbname.
DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL", ""))
if not DATABASE_URL:
    raise RuntimeError("Не задан DATABASE_URL в .env")
if not DATABASE_URL.startswith("postgresql+asyncpg://"):
    raise RuntimeError(
        "DATABASE_URL должен быть строкой подключения PostgreSQL "
        "(postgresql+asyncpg://... или postgresql://...)"
    )

# Веб-админ-панель. Пустой ADMIN_PASSWORD полностью отключает панель.
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "").strip() or TOKEN
ADMIN_SESSION_TTL = int(os.getenv("ADMIN_SESSION_TTL", "43200"))
# Порт отдельного запуска админ-панели (python admin_server.py).
ADMIN_PORT = int(os.getenv("ADMIN_PORT", str(PORT + 1)))

# AI-ассистент (Ollama). Пустой OLLAMA_HOST — http://localhost:11434.
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b").strip() or "qwen2.5:1.5b"
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "").strip()
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "60"))
# Таймаут установки соединения и размер пула HTTP-соединений к Ollama.
OLLAMA_CONNECT_TIMEOUT = float(os.getenv("OLLAMA_CONNECT_TIMEOUT", "5"))
OLLAMA_POOL_SIZE = int(os.getenv("OLLAMA_POOL_SIZE", "10"))
# Сколько секунд ждать подтверждения разобранной AI-команды.
AI_PENDING_TTL = int(os.getenv("AI_PENDING_TTL", "600"))

# Redis для временного состояния (AI-заявки, лимиты входа).
# Пусто — состояние хранится в памяти процесса (не для нескольких экземпляров).
REDIS_URL = os.getenv("REDIS_URL", "").strip()
REDIS_TIMEOUT = float(os.getenv("REDIS_TIMEOUT", "2"))

# S3/MinIO для картинок товаров. Пустой S3_ENDPOINT отключает хранилище
# (загрузка вернёт понятную ошибку, товары показывают заглушку).
S3_ENDPOINT = os.getenv("S3_ENDPOINT", "http://127.0.0.1:9000").strip().rstrip("/")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "minioadmin").strip()
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "minioadmin").strip()
S3_BUCKET = os.getenv("S3_BUCKET", "lira-beauty").strip() or "lira-beauty"
S3_REGION = os.getenv("S3_REGION", "us-east-1").strip() or "us-east-1"
S3_TIMEOUT = float(os.getenv("S3_TIMEOUT", "5"))
# Максимальный размер загружаемой картинки товара, байт (по умолчанию 5 МБ).
MAX_PRODUCT_IMAGE_BYTES = int(
    os.getenv("MAX_PRODUCT_IMAGE_BYTES", str(5 * 1024 * 1024))
)

# Структурированное логирование: JSON по умолчанию, console — для разработки.
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
LOG_FORMAT = os.getenv("LOG_FORMAT", "json").strip().lower() or "json"

# Внутренний сервер мониторинга (Prometheus /metrics и детальный /health).
# По умолчанию только loopback; METRICS_PORT=0 или пусто — сервер не запускается.
METRICS_HOST = os.getenv("METRICS_HOST", "127.0.0.1").strip() or "127.0.0.1"
_METRICS_PORT_RAW = os.getenv("METRICS_PORT", "9090").strip()
METRICS_PORT = int(_METRICS_PORT_RAW) if _METRICS_PORT_RAW else 0
# Необязательный Bearer-токен для /metrics и /health служебного сервера.
OBSERVABILITY_TOKEN = os.getenv("OBSERVABILITY_TOKEN", "").strip()
