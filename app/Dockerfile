# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.13.6-slim-bookworm

FROM ${PYTHON_IMAGE} AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY requirements.txt ./requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install -r requirements.txt \
    && /opt/venv/bin/python -m pip check

FROM ${PYTHON_IMAGE} AS runtime
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ARTIFACT_ROOT=/app/models \
    PORT=5000 \
    LOG_LEVEL=INFO \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 forecasting \
    && useradd --uid 10001 --gid forecasting --no-create-home --home-dir /tmp forecasting
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 app/*.py ./app/
COPY --chown=10001:10001 dags/btc_pipeline_contract.py ./dags/
COPY --chown=10001:10001 src/*.py ./src/
COPY --chown=10001:10001 gunicorn.conf.py ./gunicorn.conf.py
RUN mkdir -p /app/models /app/pipeline /run/model-state \
    && chown 10001:10001 /app/models /app/pipeline /run/model-state
USER 10001:10001
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import json,os,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','5000')+'/health',timeout=3); assert r.status==200 and json.load(r)['ready'] is True"]
CMD ["python", "-m", "gunicorn", "--config", "gunicorn.conf.py", "app.app:create_app()"]
