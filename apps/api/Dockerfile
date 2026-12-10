FROM python:3.12-slim AS os-packages

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

FROM os-packages AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean

WORKDIR /app

COPY apps/api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p "${LEAN_WORKSPACE_ROOT}"

COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/migrations ./migrations
COPY apps/api/app ./app
COPY packages/contracts/src/api-contract-version.json ./contracts/api-contract-version.json
COPY packages/execution-policy/stakes_execution_policy ./stakes_execution_policy
COPY packages/market-signals/stakes_market_signals ./stakes_market_signals
COPY packages/notifications/stakes_notifications ./stakes_notifications
COPY packages/portfolio-rules/stakes_portfolio_rules ./stakes_portfolio_rules
COPY packages/runtime-config/stakes_runtime ./stakes_runtime
RUN python -c "import json; from pathlib import Path; path = Path('contracts/api-contract-version.json'); version = json.loads(path.read_text())['version']; assert isinstance(version, int) and not isinstance(version, bool) and version > 0"
RUN python -c "import app.main; assert app.main.API_CONTRACT_VERSION > 0"

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
