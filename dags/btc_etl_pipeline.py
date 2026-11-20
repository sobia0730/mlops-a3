"""Phase 2 pipeline orchestration; execution stays disabled until deployment approval.

Importing this module performs no project I/O or network operations. HTTP work is
gated behind BTC_PIPELINE_PHASE2_ENABLED and the DAG remains paused on creation.
"""
from datetime import datetime, timedelta, timezone
import os

from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowSkipException
from airflow.timetables.trigger import CronTriggerTimetable

from btc_pipeline_contract import STAGES, make_run_context
from btc_worker_client import execute_worker_stage, reload_candidate
from btc_activation_approval import verify_activation_approval

PHASE2_ENABLED = os.environ.get("BTC_PIPELINE_PHASE2_ENABLED", "").lower() == "true"


@task(retries=0)
def prepare_run():
    context = get_current_context()
    run = context["dag_run"]
    # Never use wall-clock 'now': manual/scheduled retries retain the same cutoff.
    anchor = (context.get("data_interval_end") or getattr(run, "run_after", None)
              or getattr(run, "start_date", None))
    return make_run_context(context["dag"].dag_id, run.run_id, anchor)


@task
def worker_stage(previous_result, stage):
    if not PHASE2_ENABLED:
        raise AirflowSkipException("Phase 2 worker execution is disabled pending approval.")
    if previous_result is None:
        raise ValueError("The previous pipeline task returned no result")
    context = get_current_context()["ti"].xcom_pull(task_ids="prepare_run")
    return execute_worker_stage(stage, context)


@task(retries=0)
def activate_registered_candidate(registration):
    if not PHASE2_ENABLED:
        raise AirflowSkipException("Phase 2 model activation is disabled pending approval.")
    if not isinstance(registration, dict) or not registration.get("model_version"):
        raise ValueError("Registration task did not return a model version")
    context = get_current_context()["ti"].xcom_pull(task_ids="prepare_run")
    version = verify_activation_approval(registration, context)
    return reload_candidate(version)


@dag(
    dag_id="btc_etl_pipeline",
    schedule=CronTriggerTimetable("0 1 * * *", timezone="UTC"),
    start_date=datetime(2026, 11, 20, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    max_active_tasks=1,
    is_paused_upon_creation=True,
    default_args={"retries": 0, "execution_timeout": timedelta(minutes=20)},
    tags=["btc", "phase2-gated"],
    doc_md="""### Part C Phase 2 — execution gated
Daily at 01:00 UTC (06:00 Pakistan time), catchup disabled, one active run.
This DAG is initially paused. Worker calls and model activation remain gated by
BTC_PIPELINE_PHASE2_ENABLED, which is false unless explicitly configured.
The worker performs allow-listed operations and model activation validates the
registered candidate before updating the API deployment state.
""",
)
def btc_etl_pipeline():
    reference = prepare_run()
    for stage in STAGES:
        options = {"task_id": stage, "retries": 2 if stage == "fetch" else 0}
        if stage == "fetch":
            options.update(retry_delay=timedelta(minutes=5), retry_exponential_backoff=True,
                           max_retry_delay=timedelta(minutes=20))
        reference = worker_stage.override(**options)(reference, stage)
    registration = worker_stage.override(task_id="register_candidate")(reference, "register_candidate")
    activate_registered_candidate(registration)


dag = btc_etl_pipeline()
