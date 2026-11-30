# Airflow with the pipeline installed in its own virtual environment.
#
# Airflow and the pipeline pin different versions of shared libraries (SQLAlchemy, pandas),
# so the pipeline lives in /opt/pipeline/.venv and the DAG calls its CLI. Neither can break
# the other, and every task is the same command a developer runs locally.
FROM apache/airflow:3.4.0

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

USER root
RUN mkdir -p /opt/pipeline && chown airflow:root /opt/pipeline
USER airflow
WORKDIR /opt/pipeline

# Install the locked dependencies first, so code changes do not reinstall them.
ENV UV_PYTHON_INSTALL_DIR=/opt/pipeline/python \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
COPY --chown=airflow:root pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY --chown=airflow:root README.md ./
COPY --chown=airflow:root src ./src
RUN uv sync --locked --no-dev --no-editable \
    && /opt/pipeline/.venv/bin/moringa-pipeline --help > /dev/null

WORKDIR /opt/airflow
