# The pipeline CLI and the dashboard (Flask + Dash, served by gunicorn) in one image.
# docker-compose.yml runs it twice: pipeline-init (the CLI, once) and dashboard (the default).
#
# Same locked dependencies as the pipeline (uv.lock), no Airflow. Runs as a non-root user.
# Config (conf/dashboard_users.yaml) is mounted at run time; passwords and the session key
# come from the environment, never from the image.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

# Install as the runtime user: a `chown -R` afterwards would copy the whole venv into a new
# layer and roughly triple the image size.
RUN useradd --create-home --uid 10001 app && mkdir /app && chown app /app
USER app
WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY --chown=app pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=10001 \
    uv sync --locked --no-dev --no-install-project
COPY --chown=app README.md ./
COPY --chown=app src ./src
COPY --chown=app conf ./conf
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=10001 \
    uv sync --locked --no-dev --no-editable \
    && moringa-pipeline --help > /dev/null
EXPOSE 8050
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8050/healthz')"
# Two worker processes with four threads each. Each worker keeps its own query cache; the
# cache key includes the latest pipeline run, so workers never serve different data versions.
CMD ["gunicorn", "--bind", "0.0.0.0:8050", "--workers", "2", "--threads", "4", \
     "--access-logfile", "-", "moringa_bi.app:create_app()"]
