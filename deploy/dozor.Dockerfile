# Образ приложения dozor. Контекст сборки — backend/.
FROM python:3.12-slim

# Версия uv совпадает с версией у разработчика в Windows; latest не использовать
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
# docker CLI для stand/ctl.sh — панель управления стендом, функция 005; версия как у Docker в WSL
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker

# libcairo2 — для CairoSVG; fonts-dejavu-core — кириллица в подписях SVG-планов
RUN apt-get update \
    && apt-get install -y --no-install-recommends libcairo2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

COPY alembic.ini ./
COPY dozor/ ./dozor/
COPY migrations/ ./migrations/

CMD ["python", "-m", "dozor"]
