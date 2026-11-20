"""Candidate publication tests use synthetic data and mocked model inference."""
import json
import os
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import candidate_registry
from src.common import digest
from dags.btc_pipeline_contract import make_run_context
from src.pipeline_steps import PipelineRun, existing_training_adapter
from app.model_service import ModelService


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    allowed_root = tmp_path / "pipeline"
    attempt = allowed_root / "a" / "tr-synthetic"
    candidate_dir = attempt / "registry" / "synthetic-candidate"
    candidate_dir.mkdir(parents=True)
    registrations = attempt / "registrations"
    registrations.mkdir()
    data_dir = allowed_root / "data" / "processed"
    data_dir.mkdir(parents=True)

    dates = pd.date_range(end=pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
                          - pd.Timedelta(days=1), periods=40)
    close = 100 + np.arange(len(dates)) * 0.1
    data_path = data_dir / "history.csv"
    pd.DataFrame({"date": dates, "open": close, "high": close + 2,
                  "low": close - 2, "close": close, "volume": 1000.0}).to_csv(data_path, index=False)
    version = candidate_dir.name

    def window(origin):
        date = pd.Timestamp(origin)
        return {
            "origin": date.strftime("%Y-%m-%d"),
            "target_dates": [(date + pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)],
            "model": {"MAE": 1.0, "RMSE": 1.0, "MAPE": 1.0},
            "persistence": {"MAE": 2.0, "RMSE": 2.0, "MAPE": 2.0},
        }

    latest = dates[-1]
    metrics = {
        "validation": [window(latest - timedelta(days=28)),
                       window(latest - timedelta(days=21)),
                       window(latest - timedelta(days=14))],
        "test": window(latest - timedelta(days=7)),
        "promotion_passed": True,
        "promotion_max_mae_ratio": 1.0,
        "evaluation_note": "Synthetic quality-gate fixture.",
    }
    predictions = [{"date": (latest + pd.Timedelta(days=i)).strftime("%Y-%m-%d"),
                    "predicted_close": 101.0 + i} for i in range(1, 8)]
    metadata = {
        "model_version": version, "horizon": 7, "symbol": "BTC-USD", "currency": "USD",
        "feature_order": ["close"], "data_path": str(data_path),
        "data_sha256": digest(data_path), "last_observed_date": latest.strftime("%Y-%m-%d"),
    }
    model_path = candidate_dir / "model.joblib"
    model_path.write_bytes(b"synthetic model bytes")
    (candidate_dir / "metadata.json").write_text(json.dumps(metadata))
    (candidate_dir / "metrics.json").write_text(json.dumps(metrics))
    (candidate_dir / "forecast.json").write_text(json.dumps(
        {"model_version": version, "predictions": predictions}))
    (candidate_dir / "complete.json").write_text(json.dumps(
        {"model_version": version, "model_sha256": digest(model_path)}))
    (registrations / f"{version}.json").write_text(json.dumps(
        {"model_version": version, "stage": "eligible"}))

    monkeypatch.setattr(candidate_registry, "load_artifact", lambda *args: (object(), metadata))
    monkeypatch.setattr(candidate_registry, "forecast", lambda model, saved, data: {
        "model_version": version, "predictions": predictions,
    })
    return allowed_root, candidate_dir, metadata, metrics


def test_eligible_candidate_is_validated_registered_and_idempotent(candidate, tmp_path):
    allowed_root, candidate_dir, _, _ = candidate
    artifact_root = tmp_path / "serving"
    first = candidate_registry.publish_candidate(candidate_dir, allowed_root, artifact_root)
    second = candidate_registry.publish_candidate(candidate_dir, allowed_root, artifact_root)
    assert first == second
    assert first["registered"] is True
    assert (artifact_root / "registry" / "synthetic-candidate" / "complete.json").is_file()
    assert (artifact_root / "data" / "processed" / "synthetic-candidate" /
            "btc_usd_daily.csv").is_file()
    assert json.loads((artifact_root / "registrations" / "synthetic-candidate.json").read_text()) == {
        "model_version": "synthetic-candidate", "stage": "eligible",
    }


def test_failed_quality_gate_has_no_published_side_effects(candidate, tmp_path):
    allowed_root, candidate_dir, _, _ = candidate
    metrics_path = candidate_dir / "metrics.json"
    metrics = json.loads(metrics_path.read_text())
    metrics["promotion_passed"] = False
    metrics_path.write_text(json.dumps(metrics))
    artifact_root = tmp_path / "serving"
    with pytest.raises(candidate_registry.CandidateRejected, match="promotion gate"):
        candidate_registry.publish_candidate(candidate_dir, allowed_root, artifact_root)
    assert not artifact_root.exists()


def test_corrupt_candidate_checksum_is_rejected(candidate, tmp_path):
    allowed_root, candidate_dir, _, _ = candidate
    (candidate_dir / "model.joblib").write_bytes(b"corrupted")
    with pytest.raises(candidate_registry.CandidateRejected, match="checksum"):
        candidate_registry.publish_candidate(candidate_dir, allowed_root, tmp_path / "serving")


def test_conflicting_existing_version_is_never_overwritten(candidate, tmp_path):
    allowed_root, candidate_dir, _, _ = candidate
    artifact_root = tmp_path / "serving"
    registry = artifact_root / "registry" / "synthetic-candidate"
    registry.mkdir(parents=True)
    (registry / "untouched").write_text("existing")
    with pytest.raises(candidate_registry.CandidateRejected, match="incomplete"):
        candidate_registry.publish_candidate(candidate_dir, allowed_root, artifact_root)
    assert (registry / "untouched").read_text() == "existing"


def test_synthetic_pipeline_candidate_publishes_and_loads_once(tmp_path, monkeypatch):
    cutoff = pd.Timestamp.now(tz="UTC").normalize()
    context = make_run_context("btc_etl_pipeline", "manual__synthetic_publish",
                               cutoff.isoformat())
    pipeline = PipelineRun(tmp_path / "pipeline", context)
    dates = pd.date_range(end=cutoff.tz_localize(None) - pd.Timedelta(days=1), periods=220)
    close = 100 + np.arange(len(dates)) * 0.2 + np.sin(np.arange(len(dates)))
    history = pd.DataFrame({"date": dates, "open": close, "high": close + 2,
                            "low": close - 2, "close": close, "volume": 1000.0})

    def fake_fetch(**kwargs):
        destination = Path(os.environ["ARTIFACT_ROOT"]) / "data" / "btc_usd_daily.csv"
        destination.parent.mkdir(parents=True)
        history.to_csv(destination, index=False)
        return destination

    monkeypatch.setenv("PROMOTION_MAX_MAE_RATIO", "1000000000")
    pipeline.fetch(fetcher=fake_fetch)
    pipeline.validate_preprocess()
    pipeline.engineer_features()
    pipeline.train_candidate(trainer=existing_training_adapter, trees=5)
    assert pipeline.inspect_evaluation()["promotion_passed"] is True

    artifact_root = tmp_path / "serving"
    first = pipeline.register_candidate(artifact_root)
    manifest = pipeline.manifest_path.read_bytes()
    second = pipeline.register_candidate(artifact_root)
    assert first == second
    assert pipeline.manifest_path.read_bytes() == manifest
    assert first["model_version"]

    service = ModelService({"ARTIFACT_ROOT": str(artifact_root),
                            "MODEL_VERSION": first["model_version"],
                            "MODEL_STATE_FILE": str(tmp_path / "deployment.json")})
    assert service.ready
    assert service.version == first["model_version"]
