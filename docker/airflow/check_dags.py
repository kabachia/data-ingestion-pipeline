"""CI check: every DAG imports inside the real Airflow image, and the pipeline DAG has the
expected shape. Run with:

    docker run --rm -v ./airflow/dags:/opt/airflow/dags:ro -v ./docker/airflow:/check:ro \
        moringa-airflow:local python /check/check_dags.py
"""

import sys

from airflow.dag_processing.dagbag import DagBag

EXPECTED_TASKS = {"migrate", "start_run", "extract", "transform", "load", "check"}

bag = DagBag("/opt/airflow/dags")
if bag.import_errors:
    for path, error in bag.import_errors.items():
        print(f"IMPORT ERROR {path}:\n{error}", file=sys.stderr)
    sys.exit(1)

dag = bag.dags.get("moringa_admissions_pipeline")
if dag is None:
    sys.exit(f"DAG moringa_admissions_pipeline not found; found {sorted(bag.dags)}")
missing = EXPECTED_TASKS - set(dag.task_ids)
if missing:
    sys.exit(f"DAG is missing tasks {sorted(missing)}")
print(f"OK: {sorted(bag.dags)} with tasks {dag.task_ids}")
