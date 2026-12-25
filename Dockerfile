# syntax=docker/dockerfile:1.7

# Конкретная версия базового образа Python.
ARG PYTHON_IMAGE=python:3.13.2-slim-bookworm

# ── Стадия сборки: ставим зависимости в отдельное виртуальное окружение ──
FROM ${PYTHON_IMAGE} AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt ./
RUN pip install --no-cache-dir --requirement requirements.txt

# ── Стадия запуска: только рантайм, без компиляторов и исходников сборки ──
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:$PATH" \
    HOME=/home/lira \
    TMPDIR=/tmp

# Непривилегированный пользователь без логина и без прав на запись в код.
RUN groupadd --system --gid 10001 lira \
    && useradd --system --uid 10001 --gid lira --no-create-home \
       --home-dir /home/lira --shell /usr/sbin/nologin lira \
    && mkdir -p /app /home/lira \
    && chown root:root /app /home/lira \
    && chmod 0555 /app /home/lira

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv

# Код принадлежит root и доступен пользователю lira только на чтение/исполнение.
COPY --chown=root:root alembic.ini api_server.py admin_server.py bot.py bot_only.py ./
COPY --chown=root:root lira_beaty ./lira_beaty
COPY --chown=root:root migrations ./migrations

# Единственный файл, который приложению разрешено перезаписывать при старте
# (write_client_config). Каталог остаётся read-only для пользователя.
RUN touch /app/lira_beaty/web/static/config.js \
    && chmod -R a-w /app \
    && chown lira:lira /app/lira_beaty/web/static/config.js \
    && chmod 0644 /app/lira_beaty/web/static/config.js

USER lira

EXPOSE 8080 8081

ENTRYPOINT ["python"]
CMD ["api_server.py"]
