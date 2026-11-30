"""
### Moringa admissions pipeline

Rebuilds the admissions funnel and revenue warehouse from the source extracts, every Monday
at 06:00 Nairobi time, before the weekly review that used to be rebuilt by hand.

`migrate → start_run → extract → transform → load → check → finish_success`

Each task runs one `moringa-pipeline` command from the pipeline's own virtual environment
(`/opt/pipeline/.venv`), sharing the Airflow run ID as the pipeline run ID, so a run's row
counts, rejects and data-quality results in `ops.*` line up with this DAG run.

**Retries.** Steps retry twice, 5 then 10 minutes apart, for transient problems such as the
database restarting. Every step is idempotent, so a retry is always safe. `check` does not
retry: a failed data-quality check is a data problem, and rerunning it would give the same
answer.

**Failure.** If any step fails for good, `finish_failed` marks the pipeline run failed in
`ops.pipeline_runs` (the dashboard shows it) and sends one Slack alert with the error and the
failed checks. The DAG run itself is marked failed.
"""

from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PIPELINE = "/opt/pipeline/.venv/bin/moringa-pipeline"
# The Airflow run ID becomes the pipeline run ID. Passed through the environment rather than
# pasted into the command, so its characters ("+", ":") never need shell quoting.
RUN_ENV = {"RUN_ID": "{{ run_id }}"}

default_args = {
    "owner": "data-engineering",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=30),
    "execution_timeout": timedelta(minutes=30),
}


def pipeline_step(task_id: str, command: str, **kwargs) -> BashOperator:
    return BashOperator(
        task_id=task_id,
        bash_command=f'{PIPELINE} {command} --run-id "$RUN_ID"',
        env=RUN_ENV,
        append_env=True,  # keep the container's environment (warehouse settings, webhook)
        **kwargs,
    )


with DAG(
    dag_id="moringa_admissions_pipeline",
    description="Source extracts -> raw -> staging -> star schema, with data-quality checks",
    schedule="0 6 * * 1",  # Mondays 06:00
    start_date=pendulum.datetime(2026, 11, 2, tz="Africa/Nairobi"),
    catchup=False,  # the sources are full extracts: one run brings everything up to date
    max_active_runs=1,  # runs write the same tables; never let two overlap
    default_args=default_args,
    doc_md=__doc__,
    tags=["moringa", "warehouse"],
) as dag:
    migrate = BashOperator(task_id="migrate", bash_command=f"{PIPELINE} migrate")
    start_run = pipeline_step("start_run", "start-run")
    extract = pipeline_step("extract", "extract")
    transform = pipeline_step("transform", "transform")
    load = pipeline_step("load", "load")
    check = pipeline_step("check", "check", retries=0)
    finish_success = pipeline_step("finish_success", "finish-run --status success")
    finish_failed = pipeline_step(
        "finish_failed", "finish-run --status failed", trigger_rule="one_failed"
    )

    migrate >> start_run >> extract >> transform >> load >> check >> finish_success
    [migrate, start_run, extract, transform, load, check] >> finish_failed
