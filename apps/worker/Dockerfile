ARG LEAN_ENGINE_IMAGE=quantconnect/lean:17748
ARG LEAN_ENGINE_VERSION=17748

FROM ${LEAN_ENGINE_IMAGE} AS runtime

ARG LEAN_ENGINE_IMAGE
ARG LEAN_ENGINE_VERSION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEAN_ENGINE_IMAGE=${LEAN_ENGINE_IMAGE} \
    LEAN_ENGINE_VERSION=${LEAN_ENGINE_VERSION} \
    LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean

WORKDIR /app

COPY apps/worker/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && mkdir -p \
        "${LEAN_WORKSPACE_ROOT}/projects" \
        "${LEAN_WORKSPACE_ROOT}/data" \
        "${LEAN_WORKSPACE_ROOT}/results"

COPY apps/worker/app ./app
COPY packages/execution-policy/stakes_execution_policy ./stakes_execution_policy
COPY packages/runtime-config/stakes_runtime ./stakes_runtime

ENTRYPOINT []
CMD ["python", "-m", "app.main"]
