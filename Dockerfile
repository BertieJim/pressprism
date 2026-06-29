# World Headlines — production image.
# Includes Scrapling's stealth browser (Chromium + Camoufox) for the
# anti-bot fetch fallback, so the scraper has full coverage.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

# uv (fast resolver/installer), matching the project's tooling
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

# 1) Python deps first (cached unless the lockfile changes)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2) Browser system libraries + the browsers themselves.
#    playwright install-deps pulls the apt packages (covers Chromium + Firefox,
#    which also satisfies the Firefox-based Camoufox); scrapling install fetches
#    the actual browser binaries into the image.
RUN uv run playwright install-deps \
    && uv run scrapling install \
    && rm -rf /var/lib/apt/lists/*

# 3) Application source, then install the project itself
COPY . .
RUN uv sync --frozen --no-dev

ENV HOST=0.0.0.0 \
    PORT=8400 \
    FASTEMBED_CACHE=/app/data/fastembed
EXPOSE 8400

CMD ["uv", "run", "python", "-m", "headlines", "serve"]
