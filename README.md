# Lira Beauty — запуск с настройками через .env

## 1. Установка
```bash
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### Весь стек в Docker Compose (рекомендуется)

`docker-compose.yml` поднимает весь проект: `api` (Mini App API и `/admin`), `bot` (Telegram polling), `admin` (отдельная админ-панель на `8081`), `postgres`, `redis`, `ollama` и `minio`. Перед запуском:

```bash
cp .env.example .env   # заполните BOT_TOKEN, WEBAPP_URL и API_BASE_URL
docker compose up -d --build
docker compose ps
```

Что происходит при старте:

- `api`, `bot` и `admin` собираются из одного `Dockerfile` (Python 3.13.2, версии зависимостей зафиксированы в `requirements.txt`). Версии сервисных образов тоже закреплены: `postgres:16.4-bookworm`, `redis:7.4.9-alpine`, `ollama/ollama:0.40.25`, `coollabsio/minio:RELEASE.2025-10-15T17-29-55Z`.
- `ollama-warmup` после готовности `ollama` скачивает модель `OLLAMA_MODEL` и делает пробный запрос, чтобы веса были загружены в память. `api`, `bot` и `admin` стартуют только после его успешного завершения (`service_completed_successfully`). Модель хранится в томе `ollama-models`, поэтому при следующих запусках скачивание не требуется.
- Внутренние адреса (`postgres:5432`, `redis:6379`, `ollama:11434`, `minio:9000`) подставляются в окружение автоматически и переопределяют локальные значения из `.env`. Публичные `WEBAPP_URL`, `API_BASE_URL` и остальные настройки берутся из `.env`.
- Приложение работает не от root, а от пользователя `lira` (uid 10001): код в `/app` принадлежит root и доступен только на чтение и исполнение; записывать процесс может только `lira_beaty/web/static/config.js`. У контейнеров `api`, `bot` и `admin` сброшены capabilities и включён `no-new-privileges`.
- Адреса на хосте: Mini App API и `/admin` — `http://localhost:8080`, отдельная админка — `http://localhost:8081/admin`, детальный `/health` и `/metrics` — `http://127.0.0.1:9090/health` и `/metrics`, MinIO — `http://localhost:9000` (консоль `http://localhost:9001`), Ollama — `http://localhost:11434`, PostgreSQL — `localhost:5432`, Redis — `localhost:6379`. Порты можно переопределить переменными `API_PORT`, `ADMIN_PORT`, `API_METRICS_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `OLLAMA_PORT`, `S3_PORT`, `S3_CONSOLE_PORT`.
- Данные хранятся в томах `postgres-data`, `redis-data`, `ollama-models` и `minio-data` и переживают перезапуск. `docker compose down` останавливает контейнеры, `docker compose down -v` удаляет и данные.

Полезные команды:

```bash
docker compose logs -f api bot admin
docker compose ps
docker compose up -d --build    # пересобрать после изменений кода
docker compose exec api id      # uid=10001(lira)
```

### Только инфраструктура: Ollama, Redis и MinIO через Docker Compose
Если приложение запускается на хосте, можно поднять только инфраструктурные сервисы из того же `docker-compose.yml`:
```bash
docker compose up -d redis ollama minio
# модель скачивается и прогревается автоматически сервисом ollama-warmup
```
После этого приложение на хосте работает как обычно: `OLLAMA_HOST` можно оставить пустым (`http://localhost:11434`), `REDIS_URL=redis://127.0.0.1:6379/0`, `S3_ENDPOINT=http://127.0.0.1:9000`. Данные Redis, модели Ollama и файлы MinIO хранятся в именованных томах (`redis-data`, `ollama-models`, `minio-data`) и переживают перезапуск контейнеров. Если приложение тоже запускается в Docker-сети Compose, используйте адреса `http://ollama:11434`, `redis://redis:6379/0` и `http://minio:9000` (в полном стеке они подставляются автоматически).

MinIO доступен по S3 API на `http://127.0.0.1:9000`, веб-консоль — на `http://127.0.0.1:9001` (логин и пароль берутся из `S3_ACCESS_KEY` и `S3_SECRET_KEY`, по умолчанию `minioadmin` / `minioadmin`; в `docker-compose.yml` это же значение получает `MINIO_ROOT_USER`/`MINIO_ROOT_PASSWORD`). Бакет `S3_BUCKET` (по умолчанию `lira-beauty`) создаётся автоматически при первой загрузке картинки. Если `S3_ENDPOINT` пуст или `boto3` не установлен, загрузка картинок отключается: карточки показывают заглушку, а админка и AI-ассистент отвечают понятной ошибкой хранилища.

Можно использовать и локально установленную Ollama (`ollama serve`) — достаточно указать её адрес в `OLLAMA_HOST`. Проверка модели: `python test.py "Выложи наушники за 1500"` — должна вернуться JSON-структура `{"action": ..., "name": ..., "price": ...}`.

Запросы к Ollama идут через общий на процесс HTTP-клиент с пулом соединений (`OLLAMA_POOL_SIZE`) и раздельными таймаутами подключения и чтения (`OLLAMA_CONNECT_TIMEOUT`, `OLLAMA_TIMEOUT`). Временное состояние приложения (неподтверждённые AI-команды с TTL `AI_PENDING_TTL` и счётчики неудачных входов в админ-панель) хранится в Redis (`REDIS_URL`, таймаут операций `REDIS_TIMEOUT`), поэтому переживает перезапуск и разделяется между несколькими экземплярами приложения. Пустой `REDIS_URL` включает резервный режим «в памяти процесса» — только для разработки и тестов, без нескольких экземпляров.

## 2. Настройка
Скопируйте `.env.example` в `.env` и заполните `BOT_TOKEN`, `WEBAPP_URL` и `DATABASE_URL`.

Проект работает на PostgreSQL (асинхронный SQLAlchemy 2.0 + asyncpg) с миграциями Alembic. Создайте базу и укажите строку подключения в `.env`:

```sql
CREATE DATABASE lira_beauty;
```

```env
DATABASE_URL=postgresql+asyncpg://ПОЛЬЗОВАТЕЛЬ:ПАРОЛЬ@ХОСТ:ПОРТ/lira_beauty
```

Префиксы `postgres://` и `postgresql://` нормализуются автоматически. При первом запуске `bot.py` (или любого сервера) миграции применяются сами, после чего пустые каталоги заполняются стартовыми услугами и товарами. Вручную миграции запускаются командой `python -m alembic upgrade head`.

Для автотестов используется отдельная база PostgreSQL (по умолчанию имя основной базы с суффиксом `_test`; можно задать `TEST_DATABASE_URL`). Например:

```sql
CREATE DATABASE lira_beauty_test;
```

```bash
python -m unittest discover -s tests
```

Если в проекте остался старый файл `salon.db`, данные можно перенести в PostgreSQL:

```bash
python scripts/import_sqlite.py --replace
```

Скрипт требует, чтобы таблицы PostgreSQL были пустыми (или перезаписывает их с `--replace`), сохраняет ID и синхронизирует последовательности.

Важные параметры:
- `PORT=8080` — порт Python API.
- `API_BASE_URL=http://localhost:8080` — адрес API, который будет использовать браузер.
- `CORS_ALLOWED_ORIGINS=http://localhost:5500` — адрес frontend (origin, без пути).
- `WEBAPP_URL` — публичный HTTPS адрес frontend, который открывает Telegram.
- `PROVIDER_TOKEN` — токен платёжного провайдера; пустое значение использует Telegram Stars.
- `ADMIN_PASSWORD` — пароль веб-админ-панели `/admin`; пустое значение отключает панель.
- `ADMIN_SECRET` — секрет подписи cookie панели (по умолчанию `BOT_TOKEN`), `ADMIN_SESSION_TTL` — срок сессии в секундах, `ADMIN_PORT` — порт отдельного запуска админ-панели (по умолчанию `PORT + 1`).
- `OLLAMA_MODEL` — модель для AI-ассистента (по умолчанию `qwen2.5:1.5b`), `OLLAMA_HOST` — адрес Ollama (пусто = `http://localhost:11434`), `OLLAMA_TIMEOUT` — таймаут запроса в секундах, `OLLAMA_CONNECT_TIMEOUT` — таймаут установки соединения, `OLLAMA_POOL_SIZE` — размер пула HTTP-соединений к Ollama, `AI_PENDING_TTL` — сколько секунд ждать подтверждения команды.
- `REDIS_URL` — строка подключения Redis (`redis://127.0.0.1:6379/0`); пусто = временное состояние в памяти процесса, `REDIS_TIMEOUT` — таймаут подключения и операций Redis в секундах.
- `S3_ENDPOINT` — адрес S3-совместимого хранилища (`http://127.0.0.1:9000` для MinIO из `docker-compose.yml`; пусто отключает загрузку картинок), `S3_ACCESS_KEY` и `S3_SECRET_KEY` — ключи доступа (по умолчанию `minioadmin`/`minioadmin`), `S3_BUCKET` — бакет картинок (по умолчанию `lira-beauty`), `S3_REGION` — регион (по умолчанию `us-east-1`), `S3_TIMEOUT` — таймаут запросов к S3 в секундах (по умолчанию `5`), `MAX_PRODUCT_IMAGE_BYTES` — максимальный размер загружаемой картинки товара в байтах (по умолчанию `5242880`, 5 МБ).
- `LOG_LEVEL` — уровень логирования (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`), по умолчанию `INFO`; `LOG_FORMAT` — `json` (по умолчанию, машиночитаемые строки) или `console` (читаемый вывод для разработки).
- `METRICS_HOST` — интерфейс внутреннего сервера мониторинга (по умолчанию `127.0.0.1`, только loopback); `METRICS_PORT` — его порт (по умолчанию `9090`; `0` или пусто отключает сервер). `OBSERVABILITY_TOKEN` — необязательный Bearer-токен для `/metrics` и `/health` служебного сервера (нужен, если порт слушается не только на loopback).
- `DATABASE_URL` — обязательная строка подключения PostgreSQL (`postgresql+asyncpg://...`).
- `TEST_DATABASE_URL` — необязательная отдельная база для тестов.
- `SALON_NAME`, `CURRENCY`, `CURRENCY_SYMBOL`, `DAYS_AHEAD`, `OPEN_HOUR`, `CLOSE_HOUR`, `HOLD_SECONDS`, `ADMIN_IDS` — остальные настройки.
- `DB_PATH` — путь к старому SQLite-файлу, нужен только `scripts/import_sqlite.py`.

## 3. Запуск локально
1. В `.env` оставьте:
   `PORT=8080`
   `API_BASE_URL=http://localhost:8080`
   `CORS_ALLOWED_ORIGINS=http://localhost:5500`
2. Запустите backend: `python bot.py`.
3. Откройте папку `static` через Live Server на порту `5500`.

При запуске `bot.py` автоматически создаёт `lira_beaty/web/static/config.js` из `API_BASE_URL`. HTML читает этот конфиг, поэтому адрес API не нужно прописывать в `lira_beaty/web/static/index.html`.

### Отдельный запуск админ-панели

Если нужна только веб-панель (например, для проверки), её можно поднять без Mini App API и без Telegram-polling:

```bash
python admin_server.py                 # порт из ADMIN_PORT, по умолчанию PORT + 1
python admin_server.py --port 8081     # явный порт
python admin_server.py --host 127.0.0.1 --port 8081
```

После запуска откройте `http://localhost:8081/admin` (порт возьмите из `.env` или вывода в консоль). Используются та же PostgreSQL (`DATABASE_URL`), `ADMIN_PASSWORD` и `ADMIN_SECRET`. Объект `Bot` создаётся без polling: он нужен только для проверок Telegram и кнопки тестового счёта; остальные разделы работают и без обращений к Telegram.

Основной `python bot.py` при этом может работать параллельно на порту `PORT`. Для изолированной проверки без влияния на основную базу укажите отдельную базу PostgreSQL в `DATABASE_URL`.

### Панель запуска (GUI)

Для запуска без консоли есть окно на Tkinter (`launcher.py`) — двойной клик по `start_gui.bat` или:

```bash
python launcher.py
```

В окне две группы:

- **Всё приложение** — `bot.py` (запускает `lira_beaty/main.py`): Mini App API, `/admin` и Telegram-бот в одном процессе (обычный режим).
- **Компоненты по отдельности**:
  - **Веб-сервер** — `api_server.py`: только HTTP API Mini App, статика и `/admin` на порту `PORT`, без polling;
  - **Telegram-бот** — `bot_only.py`: только polling (команды, оплата, AI-ассистент) без своего HTTP-сервера; для Mini App нужен также веб-сервер;
  - **Админ-панель отдельно** — `admin_server.py`: только `/admin` и `/admin/api/*` на порту `ADMIN_PORT` (`PORT + 1`).

У каждого компонента своя кнопка «Запустить / Остановить» и индикатор состояния, внизу — общий журнал вывода всех процессов. Порты и ссылки берутся из `.env`; кнопки «Открыть Mini App», «Админ-панель», «Папка проекта» и `.env` открывают страницы и файлы в браузере/проводнике. При закрытии окна запущенные процессы останавливаются. Если одновременно запускается «Всё приложение», панель сама останавливает отдельные веб-сервер и бота, чтобы не было конфликта портов и двух polling. Python берётся из `.venv`, если он есть в папке проекта, иначе используется системный.

Кнопка **«Настройки»** открывает форму параметров `.env` (подключение и порты, Telegram, салон и расписание, оплата, админ-панель, Ollama, S3-хранилище / MinIO и база данных). Значения проверяются перед сохранением, комментарии и неизвестные ключи в `.env` сохраняются, отсутствующий `.env` создаётся на основе `.env.example`. После сохранения порты и ссылки в главном окне обновляются; чтобы изменения вступили в силу, запущенные компоненты нужно перезапустить.

## 4. Telegram + tuna

`localhost` на телефоне указывает на сам телефон, поэтому и страница Mini App, и API должны быть доступны по публичным HTTPS-адресам. Есть два варианта.

### Вариант A — один туннель (проще)

Backend сам раздаёт `lira_beaty/web/static/index.html` на `/`, поэтому достаточно одного туннеля к порту `8080`:

```env
WEBAPP_URL=https://lira-backend.tuna.am
API_BASE_URL=https://lira-backend.tuna.am
```

`CORS_ALLOWED_ORIGINS` можно не дублировать: origins из `WEBAPP_URL` и `API_BASE_URL` добавляются в список разрешённых автоматически. Переменная нужна только для дополнительных origin'ов.

Запустите `python bot.py`, поднимите туннель tuna к порту `8080` и откройте `https://lira-backend.tuna.am/` как Mini App. `/config.js` отдаётся из `API_BASE_URL` при каждом запросе (с `Cache-Control: no-store`), поэтому после смены адреса tuna достаточно обновить `WEBAPP_URL` и `API_BASE_URL` в `.env` и перезапустить сервер — старый адрес не закэшируется браузером.

### Вариант B — отдельный frontend-туннель (Live Server)

Если frontend раздаётся отдельно (например, Live Server на `5500`) и публикуется своим туннелем:

1. В `.env` укажите:
   ```env
   WEBAPP_URL=https://lira-frontend.tuna.am
   API_BASE_URL=https://lira-backend.tuna.am
   ```
2. Создайте файл `lira_beaty/web/static/config.local.js` из шаблона:
   ```bash
   # Windows
   copy static\config.local.example.js static\config.local.js
   # macOS / Linux
   cp lira_beaty/web/static/config.local.example.js lira_beaty/web/static/config.local.js
   ```
3. В `lira_beaty/web/static/config.local.js` подставьте адрес backend-туннеля:
   ```js
   window.APP_CONFIG = Object.assign(window.APP_CONFIG || {}, {
     API_BASE: "https://lira-backend.tuna.am",
   });
   ```
4. Перезапустите `bot.py`, обновите страницу frontend-туннеля.

`lira_beaty/web/static/config.js` генерируется ботом из `API_BASE_URL` и перезаписывается при каждом запуске; тот же адрес отдаётся по `GET /config.js` напрямую из env без кэширования. `lira_beaty/web/static/config.local.js` бот не трогает, он загружается после `config.js` и переопределяет `API_BASE`; файл добавлен в `.gitignore`. Если backend и frontend используют один и тот же туннель, `config.local.js` не нужен. Если картинка товара не загрузилась с адреса `API_BASE` (например, старый туннель уже недоступен), Mini App автоматически пробует тот же путь на текущем origin страницы и затем заглушку — поэтому смена адреса tuna не ломает изображения.

## CI (GitHub Actions)

Workflow `.github/workflows/ci.yml` запускается на каждый push и pull request и состоит из трёх задач:

- **lint** — `ruff check .` (правила из `ruff.toml`), `python -m compileall` и проверка синтаксиса inline-JS в `admin.html` и `index.html` (скрипт `scripts/check_js.py`, нужен Node.js).
- **tests** — `python -m unittest discover -s tests -v` с сервисными контейнерами `postgres:16.4-bookworm` и `redis:7.4.9-alpine`; тестовые переменные окружения заданы в workflow.
- **docker** — сборка образа `Dockerfile` через `docker/build-push-action` (без публикации, с кэшем GitHub Actions), проверка что контейнер работает не от root, и валидация `docker-compose.yml` через `docker compose config`.

Локально те же проверки:

```bash
pip install -r requirements-dev.txt
ruff check .
python -m compileall -q lira_beaty tests scripts api_server.py admin_server.py bot.py bot_only.py launcher.py
python scripts/check_js.py
python -m unittest discover -s tests
```

## Проверка
Откройте `API_BASE_URL/api/services`. Должен вернуться JSON с полями `services` и `categories`. Категории также доступны через `GET /api/categories`, а фильтрация — через `?category=...` у `/api/services` и `/api/products`. В ответе `GET /api/products` у каждого товара есть `image_url` (`/api/products/{id}/image`, если картинка загружена, иначе `/static/product-placeholder.jpg`) и `has_image`; сама картинка отдаётся по `GET /api/products/{id}/image`, а без картинки — 404, и Mini App показывает стандартную заглушку с логотипом Lira Beauty (`lira_beaty/web/static/product-placeholder.jpg`).

## Логирование и мониторинг

**Структурированные логи.** Все точки входа (`bot.py`, `api_server.py`, `admin_server.py`, `bot_only.py`) настраивают `structlog`: каждая запись приложения и сторонних библиотек (aiohttp, aiogram, SQLAlchemy) пишется в `stderr` одной JSON-строкой с полями `timestamp`, `level`, `logger`, `event` и дополнительными полями. Контекст запроса попадает в каждую запись автоматически:

- `request_id` — берётся из заголовка `X-Request-ID` (если он безопасный), иначе генерируется `req-…`; возвращается в ответе в заголовке `X-Request-ID`. Для Telegram-обновлений — `tg-<update_id>`.
- `user_id` — для HTTP-запросов Mini App привязывается после проверки подписи `initData` (в GET-запросах — middleware, в POST — обработчиком), для админ-панели — `"admin"` после входа, для Telegram — автор обновления.

Каждый HTTP-запрос завершается access-логом `http_request` (`method`, `route` — шаблон маршрута, `path`, `status`, `duration_ms`, `client_ip`, `request_id`, `user_id`); необработанные исключения логируются событием `http_request_failed` с трассировкой. AI-ассистент пишет события `ai_command_parsed` / `ai_command_parse_failed` / `ai_command_applied`, админ-панель — `admin_login_succeeded` / `admin_login_failed` / `admin_login_blocked`, бот — `telegram_update_handled` / `telegram_update_failed` и события записей/оплат. Формат переключается `LOG_FORMAT=console` для локальной отладки, уровень — `LOG_LEVEL`.

**Публичный health-check `GET /health`.** На публичных портах (`PORT` Mini App API и `ADMIN_PORT` отдельной админ-панели) доступен только лёгкий liveness-ответ `{"status": "ok"}` (HTTP 200) без обращений к PostgreSQL, Redis и Ollama. Маршрут `/metrics` на публичных портах не зарегистрирован и возвращает 404.

**Внутренний сервер мониторинга** (`METRICS_HOST:METRICS_PORT`, по умолчанию `http://127.0.0.1:9090`) поднимается отдельным aiohttp-приложением в том же event loop, что и основной сервер: `bot.py` (`lira_beaty/main.py`) и `api_server.py` запускают его, когда `METRICS_PORT > 0`, и останавливают вместе с процессом. `admin_server.py` по умолчанию его не занимает, чтобы не конфликтовать с основным приложением; при необходимости порт можно включить флагом `python admin_server.py --metrics-port 9091`. `bot_only.py` своего HTTP-сервера не имеет и мониторинга не запускает. Не публикуйте `METRICS_PORT` через туннель или внешний reverse-proxy; если сервис всё же слушает не только loopback (`METRICS_HOST=0.0.0.0` для Docker-сети или PaaS), задайте `OBSERVABILITY_TOKEN`.

Служебное приложение отдаёт:

- **`GET /health`** — полную параллельную проверку зависимостей: PostgreSQL (`select 1`), Redis (`PING`; при пустом `REDIS_URL` — резервный режим в памяти) и Ollama (список моделей и наличие `OLLAMA_MODEL`). Ответ (HTTP 200 для `ok` и `degraded`, HTTP 503 для `unhealthy`):

```json
{
  "status": "ok",
  "ok": true,
  "service": "lira-beauty",
  "checked_at": "2026-01-01T12:00:00Z",
  "checks": {
    "database": {"ok": true, "status": "ok", "detail": "...", "latency_ms": 1.2},
    "redis": {"ok": true, "status": "ok", "detail": "...", "latency_ms": 0.8},
    "ollama": {"ok": true, "status": "ok", "detail": "...", "latency_ms": 25.4}
  }
}
```

  - `ok` → HTTP 200: все зависимости доступны.
  - `degraded` → HTTP 200: приложение работает, но Redis в режиме памяти или недоступна Ollama (AI-ассистент временно не работает).
  - `unhealthy` → HTTP 503: недоступна обязательная зависимость — PostgreSQL или настроенный Redis.

- **`GET /metrics`** — формат Prometheus (`text/plain; version=0.0.4`). Перед отдачей обновляются gauges доступности зависимостей (`lira_dependency_up{dependency=...}`, `lira_health_status`, `lira_dependency_check_duration_seconds`). Прикладные метрики:

  - `lira_http_requests_total{method,route,status}` и `lira_http_request_duration_seconds{method,route}` — HTTP-запросы по шаблону маршрута;
  - `lira_http_requests_in_progress{method}` — запросы в обработке;
  - `lira_ai_parse_total{result}`, `lira_ai_parse_duration_seconds`, `lira_ai_apply_total{action,ok}` — AI-ассистент;
  - `lira_admin_login_total{result}` — попытки входа в админ-панель;
  - стандартные `python_*` / `process_*` метрики процесса.

Если задан `OBSERVABILITY_TOKEN`, оба служебных маршрута требуют заголовок `Authorization: Bearer <токен>` (сравнение через `hmac.compare_digest`); без него или с неверным токеном возвращается 401. На публичных портах `:8080` и `:8081` эти маршруты недоступны, в том числе `/metrics` → 404.

Примеры для локальной проверки и Prometheus:

```bash
curl http://127.0.0.1:9090/health
curl http://127.0.0.1:9090/metrics
# если задан OBSERVABILITY_TOKEN:
curl -H "Authorization: Bearer $OBSERVABILITY_TOKEN" http://127.0.0.1:9090/metrics
```

Цель scrape для Prometheus по умолчанию: `http://127.0.0.1:9090/metrics` (при запуске Prometheus в контейнере на той же машине — `http://host.docker.internal:9090/metrics`; для доступа из другой машины или контейнера задайте `METRICS_HOST` и обязательно `OBSERVABILITY_TOKEN`).

## Админ-панель

1. Задайте `ADMIN_PASSWORD` в `.env` и перезапустите `bot.py`.
2. Откройте `http://localhost:8080/admin` (или `API_BASE_URL/admin` через туннель).
3. Введите пароль. Сессия хранится в подписанной HttpOnly cookie `ADMIN_SESSION_TTL` секунд (серверного хранилища сессий нет), а счётчик неудачных попыток входа по IP хранится в Redis: после 10 ошибок за 10 минут вход временно блокируется.

Возможности панели:

- **Обзор** — оплаты и выручка за сегодня, активные брони, клиенты, услуги, товары, промокоды, график за 7 дней и текущая конфигурация.
- **Заказы** — фильтры по статусу/дате/поиску, карточка заказа с клиентом, услугой, суммой, промокодом, `charge_id` и сроком удержания брони; отмена неоплаченной записи (`pending`) и переход к редактированию записи.
- **Календарь** — помесячная сетка записей с цветами по статусам (оплачено, ожидает, отменено, тестовая). Кликабельна вся ячейка дня: клик по квадрату открывает форму новой записи с подставленной датой (по умолчанию выбирается первая активная услуга, её цена и статус «Оплачено», цену можно изменить вручную). Клик по чипу записи открывает форму редактирования: услуга, дата, время, клиент, стоимость и статус. При сохранении проверяются рабочие часы, длительность услуги и пересечения с другими активными записями (оплаченными и неистёкшими бронями); сохранение `pending` обновляет срок удержания слота.
- **Товары** — категории создаются, переименовываются и удаляются (пустые) прямо на вкладке, там же в каждой категории есть кнопка «+ Товар» для создания товара в ней; категории хранятся в таблице `product_categories` (миграция `0003_product_categories`), переименование категории обновляет категорию её товаров. В списке видны все товары из базы (включая скрытые) в виде карточек с превью картинки (или заглушкой по умолчанию), названием, категорией, ценой и старой ценой, акцией и описанием. Клик по карточке открывает редактирование: можно менять поля товара, скрывать/показывать его (`active`) и загрузить, заменить или удалить картинку. Картинки хранятся в S3/MinIO (ключ объекта — в `products.image_key`, колонка добавлена миграцией `0002_product_images`), поддерживаются JPEG, PNG, WebP и GIF до `MAX_PRODUCT_IMAGE_BYTES` (по умолчанию 5 МБ); при замене старый объект удаляется. Если картинки нет, показывается заглушка с логотипом Lira Beauty на чёрном фоне.
- **Услуги** — редактор услуг по аналогии с товарами: карточки с поиском, создание новой услуги, редактирование названия, категории, длительности (5–1440 минут), цены и статуса «В каталоге»/«Скрыта». Услугу без записей можно удалить; если по ней уже есть записи, удаление запрещено — её можно только скрыть.
- **Ассистент** — чат с нейросетью: команда разбирается в JSON с типом (товар/услуга) и категорией, показывается админу с оценкой совпадения и кандидатами из каталога и применяется только после нажатия «Подтвердить» или выбора подходящего кандидата. К команде можно приложить изображение (кнопка «📷 Фото»): ассистент умеет добавлять/заменять и удалять картинку товара. Если совпадение неуверенное, «Подтвердить» не предлагается — админ выбирает позицию из списка.
- **Проверка** — подключение к PostgreSQL (`select 1`) и счётчики таблиц, каталог услуг, доступность Redis (`PING`), наличие `index.html`/`config.js`/`config.local.js`, доступ к Telegram Bot API, режим получения обновлений (polling/webhook), настройки оплаты, расписания и доступность Ollama; отдельная кнопка создаёт тестовый счёт, не привязанный к записи.

API панели для этих разделов: `GET/POST /admin/api/products`, `PUT /admin/api/products/{id}`, `GET/POST/DELETE /admin/api/products/{id}/image` (загрузка — `multipart/form-data` с файлом в поле `image`; GET отдаёт превью), `GET /admin/api/product-placeholder.jpg` (заглушка), `GET/POST /admin/api/categories`, `PUT/DELETE /admin/api/categories/{id}`, `GET/POST /admin/api/services`, `PUT/DELETE /admin/api/services/{id}`, `GET /admin/api/calendar?month=ГГГГ-ММ`, `POST /admin/api/orders` (новая запись), `PUT /admin/api/orders/{id}`. Все маршруты, кроме входа, защищены cookie-сессией админа. Ответы списка, создания и обновления товара содержат `has_image` и `image_url` (`/admin/api/products/{id}/image` или `/admin/api/product-placeholder.jpg`), а список товаров — ещё и `categories` с количеством товаров в каждой категории. `GET /admin/api/services` возвращает все услуги (включая скрытые), создание/обновление проверяют поля, удаление услуги с записями возвращает 409.

В Telegram админам доступны команды `/admin` (ссылка на панель), `/health` (краткий отчёт о работоспособности) и `/addservice МИНУТЫ ЦЕНА Название [--cat=категория]` (например, `/addservice 90 2800 Маникюр --cat=ногти`).

При старте бот публикует команды в меню Telegram: всем пользователям виден `/start`, а админам из `ADMIN_IDS` — ещё `/admin`, `/bookings`, `/health`, `/addservice`, `/addpromo`, `/delpromo` и `/promos`. `/admin` присылает ссылку на веб-панель (`API_BASE_URL/admin`) и кнопку «Открыть админ-панель». Если админ ещё ни разу не писал боту, его набор команд применится после следующего перезапуска.

## AI-ассистент

Ассистент понимает команды каталога **товаров и услуг**: **выложить/добавить**, **снять с продажи**, **изменить цену**, а для товаров — **добавить/заменить или удалить изображение**. Модель возвращает `action`, `item_type` (`product`/`service`), `category`, `name`, `price` и при работе с картинкой `image_action` (`set`/`delete`). Работает в двух местах:

- **Telegram** — админ (из `ADMIN_IDS`) отправляет боту обычный текст, например «Выложи крем Beaty за 700 рублей» или «Добавь услугу маникюр с покрытием за 2000». Бот показывает JSON и кнопки «Подтвердить»/«Отмена». Чтобы добавить или заменить картинку товара, отправьте **фото с подписью-командой**, например «Замени фото у крема Beaty» или «Добавь фото к шампуню Balance»; для удаления картинки достаточно текста «Удали фото у крема Beaty». Без подписи фото не принимается, а текстовая команда про картинку без фото попросит приложить снимок.
- **Веб-панель** — вкладка «Ассистент» с тем же потоком: сообщение → JSON → подтверждение → применение. Кнопка «📷 Фото» прикрепляет файл к команде (запрос уходит как `multipart/form-data` с полями `text` и `image`; JSON `{text}` тоже поддерживается).

Картинка из AI-команды сначала проверяется (JPEG/PNG/WebP/GIF и лимит `MAX_PRODUCT_IMAGE_BYTES`) и загружается временным объектом `pending/<uuid>.<ext>` в S3. При подтверждении этот ключ становится `image_key` товара (для `publish`/`update`), а старый объект картинки удаляется. При отмене, ошибке разбора/применения или если заявка не использовала временный ключ (например, команда оказалась про услугу), временный объект удаляется. В ответе разбора есть поля `image_action`, `image_attached` и `action_label`; картинки есть только у товаров, для услуг команда с `image_action` отклоняется (`can_apply: false`).

Поток намеренно разделён на два шага: `parse_command()` только разбирает текст моделью и ничего не меняет в БД; `apply_command()` вызывается после подтверждения. Неподтверждённые команды хранятся в Redis `AI_PENDING_TTL` секунд: они переживают перезапуск и видны всем экземплярам приложения, а подтверждение атомарно забирает заявку, поэтому применить её сможет только один запрос. Если модель недоступна или вернула некорректный JSON, изменения не применяются, а админ видит причину.

Названия сравниваются не по точному равенству, а по похожести. В промпт модели подмешивается снимок активного каталога (до 50 позиций; если каталог больше — релевантные запросу по словам или только список категорий), чтобы модель копировала существующие названия, а не придумывала их заново. Нормализация учитывает регистр, `ё`, пунктуацию, порядок слов, окончания и падежи через `pymorphy3` (при отсутствии пакета используется грубый стемминг), а также опечатки через символьную похожесть (`SequenceMatcher`). Поэтому «маникюр с покрытием» находит существующий «Маникюр + покрытие», «ремонт» — «Ремонт ноутбуков», а «маникбр» — «Маникюр». Категория работает как небольшой бонус к оценке активной позиции, а не жёсткий фильтр. Если похожих позиций несколько и уверенного лидера нет, ассистент попросит уточнить название, тип или категорию.

В ответе разбора (`POST /admin/api/ai/parse`) возвращаются `candidates` (до 3 похожих позиций с оценкой), `confidence` (0–100) и `can_apply`: для `delete`/`update` подтверждение доступно только при уверенном совпадении, для `publish` можно создать и новую позицию. Кандидатов можно выбрать в веб-чате или кнопкой в Telegram — тогда команда применяется к выбранной позиции с её точным названием, типом и категорией. При приблизительном совпадении категория существующей позиции не перезаписывается, а в ответе появляется пометка «Название сопоставлено с …».

Товары и услуги хранятся в разных таблицах, поэтому у каждой позиции есть тип и категория. Новая услуга, созданная ассистентом, получает длительность 60 минут — её можно изменить через `/addservice` или напрямую в БД. Снятые позиции не удаляются: у них выставляется `active=0`, история записей и покупок сохраняется. Категории товаров и услуг проиндексированы в PostgreSQL (`idx_products_category`, `idx_services_category` и составные индексы с `active`), а API отдаёт готовые списки категорий для фильтров. Изменения каталога из AI-ассистента сериализуются advisory-блокировкой PostgreSQL, а бронирования и оплаты одного дня — транзакционной блокировкой по дате, чтобы параллельные запросы не заняли один слот.

## Архитектура

```
lira_beaty/
  bot/               — Telegram-бот
    handlers/        — команды, оплата и AI-ассистент
    middlewares.py   — контекст request_id/user_id для обновлений Telegram
  web/               — HTTP API и Mini App
    app.py           — сборка aiohttp-приложения
    routes/          — маршруты Mini App и observability.py (публичный /health-liveness,
                       служебные /metrics и /health, middleware)
    static/          — интерфейс Mini App
  admin/             — веб-администраторская панель
  domain/            — доменная логика бронирований
  infrastructure/    — конфигурация, PostgreSQL (SQLAlchemy 2.0 + asyncpg), Redis-состояние (state.py),
                       S3-хранилище картинок (storage.py), структурированные логи (logging_setup.py),
                       метрики Prometheus (metrics.py), проверки зависимостей (healthchecks.py),
                       модели и авторизация Telegram
  integrations/      — AI-команды и общий пул соединений Ollama
  main.py            — сборка и запуск API + бота

migrations/          — миграции Alembic
alembic.ini          — конфигурация Alembic

tests/
  bot/               — тесты Telegram-обработчиков
  web/               — тесты HTTP-действий
  domain/            — тесты доменной логики
  infrastructure/    — тесты миграций, базы данных, S3-хранилища и структурированного логирования
  integrations/      — тесты AI-команд

bot.py               — совместимая точка входа (запускает lira_beaty/main.py)
api_server.py        — только веб-сервер: Mini App API, статика и /admin
bot_only.py          — только Telegram-бот (polling)
admin_server.py      — отдельный запуск админ-панели /admin
launcher.py          — GUI-панель запуска приложения и компонентов (Tkinter)
start_gui.bat        — запуск панели без консоли в Windows
test.py              — совместимый скрипт проверки AI
scripts/check_ai.py  — основной скрипт проверки AI
scripts/import_sqlite.py — перенос данных из старого salon.db в PostgreSQL
docker-compose.yml   — сервисы Redis (состояние), Ollama (AI-ассистент) и MinIO (S3-хранилище картинок)
.env.example         — пример конфигурации без секретов
salon.db             — старый файл SQLite (нужен только для переноса данных)
```

Потоки данных:

1. Mini App получает услуги через `GET /api/services`.
2. Mini App получает товары через `GET /api/products`; у товара есть `image_url` и `has_image`, картинка берётся из S3 через `GET /api/products/{id}/image`, а без неё показывается заглушка `/static/product-placeholder.jpg`.
3. `GET /api/availability?service_id=...` возвращает даты и помечает дни без свободных слотов.
   `GET /api/slots?date=...&service_id=...` возвращает доступное время с учётом длительности услуги.
4. Подпись `initData` проверяется сервером для профиля и всех тестовых действий.
5. Тестовые запись и покупка сохраняются со статусом `test` без списания денег; тестовая запись не занимает слот.
6. История записей и покупок клиента возвращается через `GET /api/profile`.
7. Обычная запись сохраняется со статусом `pending`, затем Telegram создаёт счёт.
8. `PreCheckoutQuery` и обработчик успешной оплаты повторно проверяют занятость времени.
9. После успешной оплаты запись переводится в `paid`, а промокод увеличивает счётчик использования.
10. Админский текст в Telegram или веб-чате отправляется в `parse_command()`; модель возвращает JSON `{action, item_type, category, name, price, image_action}`, видя активный каталог в системном промпте. Если к команде приложено фото/файл, он временно загружается в S3 (`pending/...`) и при подтверждении становится картинкой товара.
11. `analyze_command()` подбирает кандидатов и уверенность. JSON показывается админу; `apply_command()` меняет товар или услугу только после подтверждения (или выбора кандидата из каталога), отмена или истечение `AI_PENDING_TTL` оставляют БД без изменений.
12. `GET /api/categories` и поля `categories` в каталогах отдают активные категории с количеством позиций; `?category=...` фильтрует выдачу.
