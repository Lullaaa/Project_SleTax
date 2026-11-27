FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install uv for fast dependency setup
RUN pip install --no-cache-dir uv

# Copy dependency definitions first for layer caching
COPY pyproject.toml uv.lock* requirements.txt* ./

# Install project dependencies into system/uv environment
RUN if [ -f pyproject.toml ]; then \
      uv pip install --system --no-cache -r pyproject.toml || uv sync --system --no-cache; \
    elif [ -f requirements.txt ]; then \
      uv pip install --system --no-cache -r requirements.txt; \
    fi

# Copy application code, frontend, and prebuilt data/indexes
COPY src/ ./src/
COPY frontend/ ./frontend/
COPY data/ ./data/

EXPOSE 8000

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]