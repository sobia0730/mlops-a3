"""Worker HTTP boundary tests; stages are mocked and training is never run."""
from pathlib import Path

import pytest

from dags.btc_pipeline_contract import make_run_context
from src import worker_service
from src.pipeline_steps import RunBusy


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_service, "_run_stage",
                        lambda store, context, stage: {"run_key": context["run_key"], "stage": stage})
    app = worker_service.create_worker_app({
        "TESTING": True, "PIPELINE_STORE": tmp_path, "WORKER_TOKEN": "test-token",
    })
    return app.test_client(), tmp_path


def request_stage(client, stage="fetch", context=None, token="test-token"):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return client.post(f"/internal/v1/stages/{stage}",
                       headers=headers,
                       json={"context": context or make_run_context(
                           "btc_etl_pipeline", "manual__worker_test", "2024-01-01T01:00:00Z")})


def test_worker_requires_token_configuration():
    with pytest.raises(ValueError, match="WORKER_TOKEN"):
        worker_service.create_worker_app({"TESTING": True})


def test_worker_authentication_and_allow_list(worker):
    client, _ = worker
    assert request_stage(client, token="wrong").status_code == 401
    assert request_stage(client, stage="arbitrary").status_code == 404
    assert client.post("/internal/v1/stages/fetch", json={}).status_code == 401


def test_worker_validates_request_before_dispatch(worker, monkeypatch):
    client, _ = worker
    dispatched = []
    monkeypatch.setattr(worker_service, "_run_stage",
                        lambda store, context, stage: dispatched.append(stage))
    invalid_context = {"schema_version": 1, "dag_id": "btc_etl_pipeline",
                       "run_id": "manual__x", "run_key": "wrong", "cutoff": "2024-01-01T00:00:00+00:00"}
    assert request_stage(client, context=invalid_context).status_code == 400
    response = client.post("/internal/v1/stages/fetch", json={"context": {}, "command": "ignored"},
                           headers={"Authorization": "Bearer test-token"})
    assert response.status_code == 400
    assert dispatched == []


def test_worker_dispatch_is_idempotent_shape_and_single_job(worker, monkeypatch):
    client, store = worker
    context = make_run_context("btc_etl_pipeline", "manual__worker_test", "2024-01-01T01:00:00Z")
    response = request_stage(client, context=context)
    assert response.status_code == 200
    assert response.json == {"stage": "fetch",
                             "result": {"run_key": context["run_key"], "stage": "fetch"}}
    assert (Path(store) / ".worker.lock").exists()

    with worker_service._single_job(store):
        with pytest.raises(RunBusy):
            with worker_service._single_job(store):
                pass


def test_training_stage_uses_separate_process_dispatch(worker, monkeypatch):
    client, _ = worker
    dispatched = []
    monkeypatch.setattr(worker_service, "_run_training_separately",
                        lambda store, context: dispatched.append((store, context)))
    response = request_stage(client, stage="train_candidate")
    assert response.status_code == 200
    assert len(dispatched) == 1
