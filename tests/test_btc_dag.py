"""Host source checks plus real Airflow unittest checks (no task execution).

Run this file through stdin in the existing Airflow API container with BTC_DAG_FILE
set; no pytest installation or test-directory mount is needed there.
"""
import ast
import importlib.util
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

DAG_FILE = Path(os.environ.get(
    "BTC_DAG_FILE", str(Path(__file__).resolve().parents[1] / "dags" / "btc_etl_pipeline.py")))
HAS_AIRFLOW = importlib.util.find_spec("airflow") is not None
STAGES = ["prepare_run", "fetch", "validate_preprocess", "engineer_features",
          "train_candidate", "inspect_evaluation", "register_candidate", "activate_registered_candidate"]


class DagSourceChecks(unittest.TestCase):
    def test_no_heavy_project_imports(self):
        tree = ast.parse(DAG_FILE.read_text(encoding="utf-8"))
        allowed = {"datetime", "os", "airflow", "btc_pipeline_contract", "btc_worker_client",
                   "btc_activation_approval"}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertIn(node.module.split(".")[0], allowed)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], allowed)

    def test_no_promotion_reload_or_backend(self):
        tree = ast.parse(DAG_FILE.read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        forbidden = {"fetch_data", "train", "urlopen", "requests", "Popen", "system", "mkdir", "write_text"}
        for call in calls:
            name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
            self.assertNotIn(name, forbidden)


@unittest.skipUnless(HAS_AIRFLOW, "Real DAG structure tests require the existing Airflow 3.4.0 image")
class RealAirflowDagChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        importlib.import_module("airflow.sdk")  # Initialize SDK before checking project import isolation.
        spec = importlib.util.spec_from_file_location("btc_phase1_dag_under_test", DAG_FILE)
        module = importlib.util.module_from_spec(spec)
        folder = str(DAG_FILE.parent)
        sys.path.insert(0, folder)
        try:
            with patch("urllib.request.urlopen", side_effect=AssertionError("Network during DAG parsing")), \
                 patch("socket.create_connection", side_effect=AssertionError("Network during DAG parsing")), \
                 patch("pathlib.Path.mkdir", side_effect=AssertionError("Writes during DAG parsing")):
                spec.loader.exec_module(module)
        finally:
            sys.path.remove(folder)
        cls.module = module
        cls.dag = module.dag

    def test_schedule_and_safety_limits(self):
        self.assertEqual(self.dag.dag_id, "btc_etl_pipeline")
        self.assertEqual(self.dag.timetable._expression, "0 1 * * *")
        self.assertEqual(str(self.dag.timetable._timezone), "UTC")
        self.assertFalse(self.dag.catchup)
        self.assertEqual(self.dag.max_active_runs, 1)
        self.assertEqual(self.dag.max_active_tasks, 1)
        self.assertTrue(self.dag.is_paused_upon_creation)

    def test_exact_linear_dependencies(self):
        self.assertEqual(set(self.dag.task_ids), set(STAGES))
        for index, stage in enumerate(STAGES):
            operator = self.dag.get_task(stage)
            self.assertEqual(operator.upstream_task_ids, {STAGES[index - 1]} if index else set())
            self.assertEqual(operator.downstream_task_ids, {STAGES[index + 1]} if index + 1 < len(STAGES) else set())

    def test_retry_policy(self):
        fetch = self.dag.get_task("fetch")
        self.assertEqual(fetch.retries, 2)
        self.assertEqual(fetch.retry_delay, timedelta(minutes=5))
        self.assertTrue(fetch.retry_exponential_backoff)
        self.assertEqual(fetch.max_retry_delay, timedelta(minutes=20))
        for name in STAGES:
            if name != "fetch":
                self.assertEqual(self.dag.get_task(name).retries, 0)

    def test_prepare_context_stable_across_retry(self):
        context = {"dag": self.dag, "dag_run": SimpleNamespace(run_id="manual_test", run_after=None),
                   "data_interval_end": datetime(2024, 1, 1, 1, tzinfo=timezone.utc)}
        with patch.object(self.module, "get_current_context", return_value=context):
            first = self.dag.get_task("prepare_run").python_callable()
            second = self.dag.get_task("prepare_run").python_callable()
        self.assertEqual(first, second)
        self.assertEqual(first["cutoff"], "2024-01-01T00:00:00+00:00")

    def test_phase2_flag_keeps_worker_and_reload_disabled(self):
        from airflow.sdk.exceptions import AirflowSkipException
        for stage in STAGES[1:-1]:
            with self.assertRaises(AirflowSkipException):
                self.dag.get_task(stage).python_callable({"run_key": "test"}, stage)
        with self.assertRaises(AirflowSkipException):
            self.dag.get_task("activate_registered_candidate").python_callable({"model_version": "test"})

    def test_enabled_tasks_use_only_the_http_clients(self):
        context = {"schema_version": 1, "dag_id": "btc_etl_pipeline", "run_id": "manual_test"}
        ti = SimpleNamespace(xcom_pull=lambda task_ids: context)
        with patch.object(self.module, "PHASE2_ENABLED", True), \
             patch.object(self.module, "get_current_context", return_value={"ti": ti}), \
             patch.object(self.module, "execute_worker_stage", return_value={"stage": "fetch"}) as worker:
            result = self.dag.get_task("fetch").python_callable({"stage": "previous"}, "fetch")
        self.assertEqual(result, {"stage": "fetch"})
        worker.assert_called_once_with("fetch", context)
        with patch.object(self.module, "PHASE2_ENABLED", True), \
             patch.object(self.module, "get_current_context", return_value={"ti": ti}), \
             patch.object(self.module, "verify_activation_approval", return_value="candidate-version") as approve, \
             patch.object(self.module, "reload_candidate", return_value={"ready": True}) as reload_api:
            result = self.dag.get_task("activate_registered_candidate").python_callable(
                {"model_version": "candidate-version"})
        self.assertEqual(result, {"ready": True})
        approve.assert_called_once_with({"model_version": "candidate-version"}, context)
        reload_api.assert_called_once_with("candidate-version")

    def test_enabled_activation_requires_independent_approval(self):
        ti = SimpleNamespace(xcom_pull=lambda task_ids: {})
        with patch.object(self.module, "PHASE2_ENABLED", True), \
             patch.object(self.module, "get_current_context", return_value={"ti": ti}), \
             patch.object(self.module, "verify_activation_approval", side_effect=ValueError("denied")), \
             patch.object(self.module, "reload_candidate") as reload_api:
            with self.assertRaises(ValueError):
                self.dag.get_task("activate_registered_candidate").python_callable({"model_version": "candidate"})
        reload_api.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
