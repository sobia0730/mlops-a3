"""Synthetic/mocked Phase 1 pipeline tests: no downloads or actual model fits."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from dags.btc_pipeline_contract import make_run_context, validate_run_context
from src.pipeline_steps import (
    PhaseOneDisabled, PipelineRun, RunBusy, RunConflict, _atomic_json,
    existing_training_adapter,
)


@pytest.fixture
def context():
    return make_run_context("btc_etl_pipeline", "manual__synthetic_test", "2024-01-01T01:00:00+00:00")


@pytest.fixture
def run(tmp_path, context):
    return PipelineRun(tmp_path / "isolated", context,
                       clock=lambda: datetime(2024, 1, 2, tzinfo=timezone.utc))


@pytest.fixture
def history():
    dates = pd.date_range(end="2023-12-31", periods=200)
    close = 100 + np.arange(200) * 0.2 + np.sin(np.arange(200))
    return pd.DataFrame({"date": dates, "open": close, "high": close + 2,
                         "low": close - 2, "close": close, "volume": 1000.0})


def fake_fetcher(frame):
    def fetch(**kwargs):
        path = Path(os.environ["ARTIFACT_ROOT"]) / "data" / "raw" / "synthetic" / "btc_usd_daily.csv"
        path.parent.mkdir(parents=True)
        frame.to_csv(path, index=False)
        return path
    return Mock(side_effect=fetch)


def prepare_features(run, history):
    run.fetch(fetcher=fake_fetcher(history))
    run.validate_preprocess()
    run.engineer_features()


def test_context_stable_retry_and_utc_cutoff(context):
    assert context == make_run_context("btc_etl_pipeline", "manual__synthetic_test",
                                       "2024-01-01T06:00:00+05:00")
    assert context["cutoff"] == "2024-01-01T00:00:00+00:00"
    assert len(context["run_key"]) == 64
    assert validate_run_context(context) == context
    assert make_run_context("dag", "../../unsafe/run:id", "2024-01-01T01:00:00Z")["run_key"].isalnum()


@pytest.mark.parametrize("field,value", [("schema_version", True), ("run_key", "bad"),
                                         ("cutoff", "2024-01-01T01:00:00Z"), ("extra", 1)])
def test_invalid_context(context, field, value):
    context[field] = value
    with pytest.raises(ValueError):
        validate_run_context(context)


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError):
        make_run_context("dag", "run", "2024-01-01")


def test_manifest_small_reference_and_idempotent_initialize(run):
    first = run.initialize()
    before = run.manifest_path.read_bytes()
    assert run.initialize() == first
    assert run.manifest_path.read_bytes() == before
    assert len(json.dumps(first)) < 1024
    assert not (run.directory / ".run.lock").exists()


def test_cutoff_cannot_change_with_same_run_key(run, context):
    run.initialize()
    changed = make_run_context(context["dag_id"], context["run_id"], "2024-01-02T01:00:00Z")
    second = PipelineRun(run.base, changed)
    before = run.manifest_path.read_bytes()
    with pytest.raises(RunConflict):
        second.initialize()
    assert run.manifest_path.read_bytes() == before


def test_fetch_reuses_existing_function_and_single_attempt(run, history, monkeypatch):
    import src.etl_fetch as etl
    fetch = fake_fetcher(history)
    monkeypatch.setattr(etl, "fetch_data", fetch)
    monkeypatch.setenv("ARTIFACT_ROOT", "original-root-must-stay")
    result = run.fetch()
    assert os.environ["ARTIFACT_ROOT"] == "original-root-must-stay"
    assert run.fetch() == result
    assert fetch.call_count == 1
    assert fetch.call_args.kwargs["attempts"] == 1
    assert fetch.call_args.kwargs["now"].isoformat() == run.context["cutoff"]


def test_fetch_failure_retry_keeps_cutoff_and_partial_attempt(run, history):
    successful = fake_fetcher(history)
    calls = []

    def fetch(**kwargs):
        calls.append(kwargs["now"])
        if len(calls) == 1:
            path = Path(os.environ["ARTIFACT_ROOT"]) / "partial.csv"
            path.write_text("partial synthetic data")
            raise TimeoutError("synthetic transport failure")
        return successful(**kwargs)
    with pytest.raises(TimeoutError):
        run.fetch(fetcher=fetch)
    failed = json.loads(run.manifest_path.read_text())["steps"]["fetch"]
    partial = run.directory / failed["attempt"] / "partial.csv"
    run.clock = lambda: datetime(2024, 1, 3, tzinfo=timezone.utc)
    reference = run.fetch(fetcher=fetch)
    assert run.fetch(fetcher=fetch) == reference
    assert calls[0] == calls[1]
    assert partial.read_text() == "partial synthetic data"
    assert run.details("fetch")["attempt_count"] == 2


def test_future_cutoff_fails_before_source(run):
    run.clock = lambda: datetime(2023, 12, 31, tzinfo=timezone.utc)
    fetch = Mock()
    with pytest.raises(ValueError, match="future"):
        run.fetch(fetcher=fetch)
    fetch.assert_not_called()


@pytest.mark.parametrize("problem", ["duplicate", "gap", "null", "zero", "current", "late"])
def test_data_validation(run, history, problem):
    if problem == "duplicate":
        history = pd.concat([history, history.tail(1)])
    elif problem == "gap":
        history = history.drop(index=50)
    elif problem == "null":
        history.loc[50, "close"] = np.nan
    elif problem == "zero":
        history.loc[50, "close"] = 0
    elif problem == "current":
        history["date"] += pd.Timedelta(days=1)
    else:
        history["date"] -= pd.Timedelta(days=1)
    run.fetch(fetcher=fake_fetcher(history))
    with pytest.raises(ValueError):
        run.validate_preprocess()
    state = json.loads(run.manifest_path.read_text())
    assert state["steps"]["validate_preprocess"]["status"] == "failed"
    assert "engineer_features" not in state["steps"]


def test_preprocess_and_features_are_idempotent_and_aligned(run, history):
    prepare_features(run, history)
    before = run.manifest_path.read_bytes()
    assert run.validate_preprocess()["stage"] == "validate_preprocess"
    assert run.engineer_features()["stage"] == "engineer_features"
    assert run.manifest_path.read_bytes() == before
    summary = run.details("engineer_features")["summary"]
    x = pd.read_csv(run.directory / summary["training_features"], index_col="date", parse_dates=True)
    y = pd.read_csv(run.directory / summary["targets"], index_col="date", parse_dates=True)
    date = x.index[20]
    close = history.set_index("date").close
    assert x.loc[date, "ma_7"] == pytest.approx(close.loc[:date].tail(7).mean())
    assert x.loc[date, "ma_30"] == pytest.approx(close.loc[:date].tail(30).mean())
    assert x.loc[date, "volatility_7"] == pytest.approx(close.pct_change().loc[:date].tail(7).std())
    assert x.loc[date, "volatility_30"] == pytest.approx(close.pct_change().loc[:date].tail(30).std())
    assert x.loc[date, "close_lag_7"] == pytest.approx(close.loc[date - pd.Timedelta(days=7)])
    assert x.loc[date, "daily_return"] == pytest.approx(close.pct_change().loc[date])
    for day in range(1, 8):
        assert y.loc[date, f"day_{day}"] == pytest.approx(close.loc[date + pd.Timedelta(days=day)])
    assert summary["horizon"] == 7


def test_changed_output_and_changed_parameters_fail_closed(run, history):
    run.fetch(fetcher=fake_fetcher(history))
    with pytest.raises(RunConflict):
        run.fetch(start="2016-01-01", fetcher=Mock())
    path = run.directory / run.details("fetch")["summary"]["raw"]
    path.write_text("tampered synthetic data")
    with pytest.raises(RunConflict):
        run.fetch(fetcher=Mock())


def test_stale_lock_not_removed(run):
    run.directory.mkdir(parents=True)
    lock = run.directory / ".run.lock"
    lock.write_text("another-owner")
    with pytest.raises(RunBusy):
        run.initialize()
    assert lock.read_text() == "another-owner"


def test_atomic_manifest_failure_preserves_prior_file(run, monkeypatch):
    run.initialize()
    before = run.manifest_path.read_bytes()
    monkeypatch.setattr("src.pipeline_steps.os.replace", Mock(side_effect=OSError("synthetic disk failure")))
    with pytest.raises(OSError):
        _atomic_json(run.manifest_path, {"changed": True})
    assert run.manifest_path.read_bytes() == before
    assert list(run.directory.glob(".manifest-*.tmp")) == []


def test_paths_and_upstream_order(run, tmp_path):
    with pytest.raises(RunConflict):
        run.engineer_features()
    outside = tmp_path / "existing.csv"
    outside.write_text("untouched")
    with pytest.raises(RunConflict):
        run.fetch(fetcher=Mock(return_value=outside))
    assert outside.read_text() == "untouched"
    with pytest.raises(RunConflict):
        run._path("../escape")


def test_live_training_disabled_without_writes(run):
    with pytest.raises(PhaseOneDisabled):
        run.train_candidate()
    assert not run.directory.exists()


def test_existing_training_adapter_with_mock_only(run, history, monkeypatch):
    import src.train_forecast as training
    prepare_features(run, history)

    def fake_train(data_path, trees):
        directory = Path(os.environ["ARTIFACT_ROOT"]) / "registry" / "synthetic-candidate"
        directory.mkdir(parents=True)
        for name in ("model.joblib", "metadata.json", "forecast.json", "complete.json"):
            (directory / name).write_text("synthetic test output only")
        (directory / "metrics.json").write_text(json.dumps({"promotion_passed": False, "test": {"MAE": 1.0}}))
        assert Path(data_path).is_relative_to(run.directory)
        assert trees == 100
        return directory
    trainer = Mock(side_effect=fake_train)
    monkeypatch.setattr(training, "train", trainer)
    first = run.train_candidate(trainer=existing_training_adapter)
    assert run.train_candidate(trainer=existing_training_adapter) == first
    assert trainer.call_count == 1
    assert run.inspect_evaluation()["promotion_passed"] is False
    assert not (run.base / "registry").exists()
    assert not (run.base / "registrations").exists()


def test_no_future_feature_leakage(run, history, tmp_path, context):
    from src.features import make_features
    origin = history.date.iloc[100]
    expected = make_features(history).loc[:origin]
    changed = history.copy()
    changed.loc[changed.date > origin, ["open", "high", "low", "close"]] *= 10
    pd.testing.assert_frame_equal(expected, make_features(changed).loc[:origin])
