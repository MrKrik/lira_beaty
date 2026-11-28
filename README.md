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

### AI-ассистент (Ollama)
Команды каталога разбирает локальная модель через [Ollama](https://ollama.com). Установите Ollama, запустите её и загрузите модель:
```bash
ollama pull qwen2.5:1.5b
ollama serve
```
Проверка модели: `python test.py "Выложи наушники за 1500"` — должна вернуться JSON-структура `{"action": ..., "name": ..., "price": ...}`. Модель и адрес сервера задаются в `.env` (`OLLAMA_MODEL`, `OLLAMA_HOST`).

## 2. Настройка
Скопируйте `.env.example` в `.env` и заполните `BOT_TOKEN` и `WEBAPP_URL`.

Важные параметры:
- `PORT=8080` — порт Python API.
- `API_BASE_URL=http://localhost:8080` — адрес API, который будет использовать браузер.
- `CORS_ALLOWED_ORIGINS=http://localhost:5500` — адрес frontend (origin, без пути).
- `WEBAPP_URL` — публичный HTTPS адрес frontend, который открывает Telegram.
- `PROVIDER_TOKEN` — токен платёжного провайдера; пустое значение использует Telegram Stars.
- `ADMIN_PASSWORD` — пароль веб-админ-панели `/admin`; пустое значение отключает панель.
- `ADMIN_SECRET` — секрет подписи cookie панели (по умолчанию `BOT_TOKEN`), `ADMIN_SESSION_TTL` — срок сессии в секундах.
- `OLLAMA_MODEL` — модель для AI-ассистента (по умолчанию `qwen2.5:1.5b`), `OLLAMA_HOST` — адрес Ollama (пусто = `http://localhost:11434`), `OLLAMA_TIMEOUT` — таймаут запроса в секундах, `AI_PENDING_TTL` — сколько секунд ждать подтверждения команды.
- `SALON_NAME`, `CURRENCY`, `CURRENCY_SYMBOL`, `DAYS_AHEAD`, `OPEN_HOUR`, `CLOSE_HOUR`, `HOLD_SECONDS`, `ADMIN_IDS`, `DB_PATH` — остальные настройки.

## 3. Запуск локально
1. В `.env` оставьте:
   `PORT=8080`
   `API_BASE_URL=http://localhost:8080`
   `CORS_ALLOWED_ORIGINS=http://localhost:5500`
2. Запустите backend: `python bot.py`.
3. Откройте папку `static` через Live Server на порту `5500`.

При запуске `bot.py` автоматически создаёт `static/config.js` из `API_BASE_URL`. HTML читает этот конфиг, поэтому адрес API не нужно прописывать в `index.html`.

## 4. Telegram + tuna

`localhost` на телефоне указывает на сам телефон, поэтому и страница Mini App, и API должны быть доступны по публичным HTTPS-адресам. Есть два варианта.

### Вариант A — один туннель (проще)

Backend сам раздаёт `static/index.html` на `/`, поэтому достаточно одного туннеля к порту `8080`:

```env
WEBAPP_URL=https://lira-backend.tuna.am
API_BASE_URL=https://lira-backend.tuna.am
CORS_ALLOWED_ORIGINS=https://lira-backend.tuna.am
```

Запустите `python bot.py`, поднимите туннель tuna к порту `8080` и откройте `https://lira-backend.tuna.am/` как Mini App. `static/config.js` создастся автоматически.

### Вариант B — отдельный frontend-туннель (Live Server)

Если frontend раздаётся отдельно (например, Live Server на `5500`) и публикуется своим туннелем:

1. В `.env` укажите:
   ```env
   WEBAPP_URL=https://lira-frontend.tuna.am
   API_BASE_URL=https://lira-backend.tuna.am
   CORS_ALLOWED_ORIGINS=https://lira-frontend.tuna.am
   ```
2. Создайте файл `static/config.local.js` из шаблона:
   ```bash
   # Windows
   copy static\config.local.example.js static\config.local.js
   # macOS / Linux
   cp static/config.local.example.js static/config.local.js
   ```
3. В `static/config.local.js` подставьте адрес backend-туннеля:
   ```js
   window.APP_CONFIG = Object.assign(window.APP_CONFIG || {}, {
     API_BASE: "https://lira-backend.tuna.am",
   });
   ```
4. Перезапустите `bot.py`, обновите страницу frontend-туннеля.

`static/config.js` генерируется ботом из `API_BASE_URL` и перезаписывается при каждом запуске. `static/config.local.js` бот не трогает, он загружается после `config.js` и переопределяет `API_BASE`; файл добавлен в `.gitignore`. Если backend и frontend используют один и тот же туннель, `config.local.js` не нужен.

## Проверка
Откройте `API_BASE_URL/api/services`. Должен вернуться JSON с полями `services` и `categories`. Категории также доступны через `GET /api/categories`, а фильтрация — через `?category=...` у `/api/services` и `/api/products`.

## Админ-панель

1. Задайте `ADMIN_PASSWORD` в `.env` и перезапустите `bot.py`.
2. Откройте `http://localhost:8080/admin` (или `API_BASE_URL/admin` через туннель).
3. Введите пароль. Сессия хранится в подписанной HttpOnly cookie `ADMIN_SESSION_TTL` секунд.

Возможности панели:

- **Обзор** — оплаты и выручка за сегодня, активные брони, клиенты, услуги, промокоды, график за 7 дней и текущая конфигурация.
- **Заказы** — фильтры по статусу/дате/поиску, карточка заказа с клиентом, услугой, суммой, промокодом, `charge_id` и сроком удержания брони; отмена неоплаченной записи (`pending`).
- **Ассистент** — чат с нейросетью: команда разбирается в JSON с типом (товар/услуга) и категорией, показывается админу и применяется к каталогу только после нажатия «Подтвердить».
- **Проверка** — `PRAGMA integrity_check`, каталог услуг, наличие `index.html`/`config.js`/`config.local.js`, доступ к Telegram Bot API, режим получения обновлений (polling/webhook), настройки оплаты, расписания и доступность Ollama; отдельная кнопка создаёт тестовый счёт, не привязанный к записи.

В Telegram админам доступны команды `/admin` (ссылка на панель), `/health` (краткий отчёт о работоспособности) и `/addservice МИНУТЫ ЦЕНА Название [--cat=категория]` (например, `/addservice 90 2800 Маникюр --cat=ногти`).

## AI-ассистент

Ассистент понимает команды каталога **товаров и услуг**: **выложить/добавить**, **снять с продажи**, **изменить цену**. Модель возвращает `action`, `item_type` (`product`/`service`), `category`, `name` и `price`. Работает в двух местах:

- **Telegram** — админ (из `ADMIN_IDS`) отправляет боту обычный текст, например «Выложи крем Beaty за 700 рублей» или «Добавь услугу маникюр с покрытием за 2000». Бот показывает JSON и кнопки «Подтвердить»/«Отмена».
- **Веб-панель** — вкладка «Ассистент» с тем же потоком: сообщение → JSON → подтверждение → применение.

Поток намеренно разделён на два шага: `parse_command()` только разбирает текст моделью и ничего не меняет в БД; `apply_command()` вызывается после подтверждения. Неподтверждённые команды живут в памяти `AI_PENDING_TTL` секунд и не переживают перезапуск. Если модель недоступна или вернула некорректный JSON, изменения не применяются, а админ видит причину.

Названия сравниваются не по точному равенству, а по похожести: учитываются регистр, `ё`, пунктуация, порядок слов, окончания и опечатки. Поэтому «маникюр с покрытием» находит существующий «Маникюр + покрытие», а не создаёт второй маникюр, а «ремонт» — «Ремонт ноутбуков». Если похожих позиций несколько, ассистент попросит уточнить название, тип или категорию. При приблизительном совпадении категория существующей позиции не перезаписывается, а в ответе появляется пометка «Название сопоставлено с …».

Товары и услуги хранятся в разных таблицах, поэтому у каждой позиции есть тип и категория. Новая услуга, созданная ассистентом, получает длительность 60 минут — её можно изменить через `/addservice` или напрямую в БД. Снятые позиции не удаляются: у них выставляется `active=0`, история записей и покупок сохраняется. Категории товаров и услуг проиндексированы в SQLite (`idx_products_category`, `idx_services_category` и составные индексы с `active`), а API отдаёт готовые списки категорий для фильтров.

## Архитектура

```
config.py            — настройки из .env
database.py          — подключение к SQLite, схема и стартовые каталоги услуг и товаров
booking.py           — доменная логика: слоты, промокоды, суммы, проверка оплаты
ai_commands.py       — AI-ассистент: разбор команд моделью Ollama, подтверждение, изменения товаров и услуг
auth.py              — проверка подписи initData Telegram
api/                 — HTTP API для Mini App
  __init__.py        — сборка aiohttp-приложения и маршруты
  middleware.py      — CORS
  errors.py          — единый формат ошибок
  pages.py           — раздача index.html
  catalog.py         — каталоги услуг и товаров, категории, доступные даты и слоты
  profile.py         — /api/profile, история записей и покупок
  checkout.py        — /api/promo, обычная и тестовая запись
  orders.py          — тестовые покупки товаров без оплаты
admin_panel/         — веб-админ-панель /admin
  __init__.py        — регистрация маршрутов панели
  auth.py            — вход по паролю, cookie-сессия, защита /admin/api/*
  orders.py          — обзор статистики, список/карточка заказов, отмена
  ai.py              — API чата: разбор, подтверждение и отмена AI-команд
  health.py          — проверки работоспособности и тестовый счёт
  pages.py           — раздача admin.html
  admin.html         — интерфейс панели
handlers/            — Telegram-бот
  __init__.py        — регистрация роутеров
  filters.py         — доступ только для админов
  start.py           — /start
  payments.py        — pre-checkout и успешная оплата
  admin.py           — /addpromo, /delpromo, /promos, /bookings, /addservice, /admin, /health
  ai.py              — текстовые команды админов: JSON от модели и подтверждение
main.py              — сборка и запуск API + бота
bot.py               — совместимая точка входа: python bot.py
static/index.html    — Mini App с отдельными разделами услуг и товаров, календарём записи и корзиной
static/config.js     — генерируемый при запуске клиентский конфиг с адресом API
static/config.local.example.js — шаблон ручного конфига для frontend-туннеля tuna
static/config.local.js — локальный override API_BASE (создаётся вручную, в .gitignore)
tests/               — unittest: слоты, тестовые действия, AI-команды
test.py              — быстрая проверка разбора команды моделью
.env.example         — пример конфигурации без секретов
salon.db             — локальное хранилище SQLite для услуг, товаров, клиентов и заказов
```

Потоки данных:

1. Mini App получает услуги через `GET /api/services`.
2. Mini App получает товары через `GET /api/products`.
3. `GET /api/availability?service_id=...` возвращает даты и помечает дни без свободных слотов.
   `GET /api/slots?date=...&service_id=...` возвращает доступное время с учётом длительности услуги.
4. Подпись `initData` проверяется сервером для профиля и всех тестовых действий.
5. Тестовые запись и покупка сохраняются со статусом `test` без списания денег; тестовая запись не занимает слот.
6. История записей и покупок клиента возвращается через `GET /api/profile`.
7. Обычная запись сохраняется со статусом `pending`, затем Telegram создаёт счёт.
8. `PreCheckoutQuery` и обработчик успешной оплаты повторно проверяют занятость времени.
9. После успешной оплаты запись переводится в `paid`, а промокод увеличивает счётчик использования.
10. Админский текст в Telegram или веб-чате отправляется в `parse_command()`; модель возвращает JSON `{action, item_type, category, name, price}`.
11. JSON показывается админу, а `apply_command()` меняет товар или услугу только после подтверждения; отмена или истечение `AI_PENDING_TTL` оставляют БД без изменений.
12. `GET /api/categories` и поля `categories` в каталогах отдают активные категории с количеством позиций; `?category=...` фильтрует выдачу.
