"""Airflow-side standard-library HTTP client tests; no network calls are made."""
import io
import json
import sys
from pathlib import Path
from urllib.error import HTTPError

import pytest

DAGS_DIR = Path(__file__).resolve().parents[1] / "dags"
sys.path.insert(0, str(DAGS_DIR))
try:
    import btc_worker_client
    from btc_pipeline_contract import make_run_context
finally:
    sys.path.remove(str(DAGS_DIR))


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


def test_worker_client_posts_only_allowlisted_stage(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["timeout"] = timeout
        seen["body"] = json.loads(request.data)
        return FakeResponse({"stage": "train_candidate", "result": {"ok": True}})

    monkeypatch.setattr(btc_worker_client, "urlopen", fake_urlopen)
    monkeypatch.setenv("BTC_WORKER_URL", "http://btc-worker:8081")
    monkeypatch.setenv("BTC_WORKER_TOKEN", "synthetic-token")
    context = make_run_context("btc_etl_pipeline", "manual__client_test", "2024-01-01T01:00:00Z")
    assert btc_worker_client.execute_worker_stage("train_candidate", context) == {"ok": True}
    assert seen == {
        "url": "http://btc-worker:8081/internal/v1/stages/train_candidate",
        "auth": "Bearer synthetic-token", "timeout": 1080, "body": {"context": context},
    }


def test_worker_client_fails_closed_for_invalid_configuration(monkeypatch):
    monkeypatch.delenv("BTC_WORKER_URL", raising=False)
    monkeypatch.delenv("BTC_WORKER_TOKEN", raising=False)
    with pytest.raises(ValueError, match="Unsupported"):
        btc_worker_client.execute_worker_stage("shell", {})
    context = make_run_context("btc_etl_pipeline", "manual__client_test", "2024-01-01T01:00:00Z")
    monkeypatch.setenv("BTC_WORKER_URL", "http://btc-worker:8081")
    with pytest.raises(ValueError, match="authentication"):
        btc_worker_client.execute_worker_stage("fetch", context)


def test_worker_client_surfaces_safe_remote_status(monkeypatch):
    def fail(request, timeout):
        raise HTTPError(request.full_url, 409, "conflict", None, io.BytesIO(b"secret"))

    monkeypatch.setattr(btc_worker_client, "urlopen", fail)
    monkeypatch.setenv("BTC_WORKER_URL", "http://btc-worker:8081")
    monkeypatch.setenv("BTC_WORKER_TOKEN", "synthetic-token")
    context = make_run_context("btc_etl_pipeline", "manual__client_test", "2024-01-01T01:00:00Z")
    with pytest.raises(btc_worker_client.WorkerRequestError, match="HTTP 409") as error:
        btc_worker_client.execute_worker_stage("fetch", context)
    assert "secret" not in str(error.value)


def test_reload_client_confirms_requested_version(monkeypatch):
    monkeypatch.setattr(btc_worker_client, "urlopen",
                        lambda request, timeout: FakeResponse({
                            "active_model_version": "candidate-version", "ready": True,
                        }))
    monkeypatch.setenv("BTC_RELOAD_URL", "http://api:5000")
    monkeypatch.setenv("BTC_RELOAD_TOKEN", "synthetic-token")
    result = btc_worker_client.reload_candidate("candidate-version")
    assert result["active_model_version"] == "candidate-version"
