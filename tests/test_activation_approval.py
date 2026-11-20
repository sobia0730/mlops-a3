"""Synthetic approval documents only; no reload calls or serving writes."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dags"))
try:
    from btc_activation_approval import ApprovalDenied, verify_activation_approval
    from btc_pipeline_contract import make_run_context
finally:
    sys.path.pop(0)


@pytest.fixture
def approval(tmp_path, monkeypatch):
    context = make_run_context("btc_etl_pipeline", "synthetic-run", "2024-01-01T01:00:00Z")
    registration = {"model_version": "synthetic", "run_key": context["run_key"]}
    approvals = tmp_path / "approvals"
    approvals.mkdir()
    artifacts = tmp_path / "models"
    directory = artifacts / "registry" / "synthetic"
    directory.mkdir(parents=True)
    model = directory / "model.joblib"
    model.write_bytes(b"synthetic-not-a-real-model")
    checksum = hashlib.sha256(model.read_bytes()).hexdigest()
    (directory / "complete.json").write_text(json.dumps({
        "model_version": "synthetic", "model_sha256": checksum}))
    record = {"schema_version": 1, "dag_id": context["dag_id"], "run_id": context["run_id"],
              "run_key": context["run_key"], "model_version": "synthetic", "model_sha256": checksum,
              "issued_at": "2024-01-01T01:00:00Z", "expires_at": "2024-01-01T02:00:00Z"}
    path = approvals / (context["run_key"] + ".json")
    path.write_text(json.dumps(record))
    # Simulate a read-only deployment mount; fixtures themselves remain temporary.
    monkeypatch.setattr("btc_activation_approval.os.access", lambda *args: False)
    kwargs = {"approval_root": approvals, "artifact_root": artifacts,
              "now": datetime(2024, 1, 1, 1, 30, tzinfo=timezone.utc)}
    return registration, context, record, path, kwargs


def test_exact_approval_valid(approval):
    registration, context, _, _, kwargs = approval
    assert verify_activation_approval(registration, context, **kwargs) == "synthetic"


@pytest.mark.parametrize("problem", ["missing", "malformed", "expired", "future", "version", "checksum",
                                     "run", "run_id", "schema", "long_lifetime", "duplicate",
                                     "tampered_model"])
def test_approval_fails_closed(approval, problem):
    registration, context, record, path, kwargs = approval
    if problem == "missing":
        path.unlink()
    elif problem == "malformed":
        path.write_text("[]")
    elif problem == "duplicate":
        path.write_text('{"schema_version":1,"schema_version":1}')
    elif problem == "tampered_model":
        (kwargs["artifact_root"] / "registry/synthetic/model.joblib").write_bytes(b"tampered")
    else:
        changes = {"expired": ("expires_at", "2024-01-01T01:01:00Z"),
                   "future": ("issued_at", "2024-01-01T01:45:00Z"),
                   "version": ("model_version", "other"), "checksum": ("model_sha256", "0" * 64),
                   "run": ("run_key", "0" * 64), "run_id": ("run_id", "other-run"),
                   "schema": ("schema_version", True),
                   "long_lifetime": ("expires_at", "2024-01-03T00:00:00Z")}
        key, value = changes[problem]
        record[key] = value
        path.write_text(json.dumps(record))
    with pytest.raises(ApprovalDenied):
        verify_activation_approval(registration, context, **kwargs)


def test_writable_approval_directory_denied(approval, monkeypatch):
    registration, context, _, _, kwargs = approval
    monkeypatch.setattr("btc_activation_approval.os.access", lambda *args: True)
    with pytest.raises(ApprovalDenied):
        verify_activation_approval(registration, context, **kwargs)


def test_registration_from_other_run_denied(approval):
    registration, context, _, _, kwargs = approval
    registration["run_key"] = "0" * 64
    with pytest.raises(ApprovalDenied):
        verify_activation_approval(registration, context, **kwargs)
