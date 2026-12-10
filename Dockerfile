FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY app_base ./app_base
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini

# Install exactly what uv.lock says (FastAPI is pinned below 0.166, ticket 356): no resolution at build time.
RUN python -m pip install --upgrade pip uv \
    && uv sync --frozen --no-dev --no-editable \
    && python -c "import cryptography, jwt; from jwt import PyJWK; assert jwt.__version__.split('.')[0] == '2'; assert PyJWK; assert cryptography.__version__"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app_base.main:app", "--host", "0.0.0.0", "--port", "8000"]
