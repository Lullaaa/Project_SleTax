# SleTax container image
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# uv installs the exact dependency versions pinned in uv.lock
RUN pip install --no-cache-dir uv

# Copy only the dependency files first so Docker can cache this slow step
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Now the application code, the web interface and the prebuilt data and vector index
COPY src/ ./src/
COPY frontend/ ./frontend/
COPY data/ ./data/

# Use the virtual environment that uv created
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

# Render provides PORT; locally it falls back to 8000.
CMD ["sh", "-c", "uvicorn src.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
