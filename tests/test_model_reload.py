"""Model deployment-state and authenticated reload tests use only synthetic versions."""
import json
from types import SimpleNamespace

import pytest

from app import app as flask_app_module
from app.app import create_app
from app.model_service import ModelService


def _bundle(version):
    return SimpleNamespace(metadata={"model_version": version},
                           metrics={"model_version": version})


def test_activation_is_idempotent_and_recovers_after_restart(tmp_path, monkeypatch):
    def load(self, config, requested_version=None, use_metadata_history=False):
        return _bundle(requested_version or config["MODEL_VERSION"])

    monkeypatch.setattr(ModelService, "_load", load)
    state_file = tmp_path / "deployment.json"
    config = {"ARTIFACT_ROOT": str(tmp_path), "MODEL_VERSION": "stable-version",
              "MODEL_STATE_FILE": str(state_file)}
    service = ModelService(config)
    watcher = ModelService(config)
    assert service.activate("candidate-version") == "candidate-version"
    assert watcher.version == "candidate-version"
    original_state = state_file.read_bytes()
    assert service.activate("candidate-version") == "candidate-version"
    assert json.loads(state_file.read_text()) == {
        "schema_version": 1, "active_version": "candidate-version",
        "previous_version": "stable-version",
    }

    restarted = ModelService(config)
    assert restarted.version == "candidate-version"
    assert restarted.rollback() == "stable-version"
    assert restarted.version == "stable-version"
    assert json.loads(state_file.read_text())["previous_version"] == "candidate-version"
    assert original_state != state_file.read_bytes()


def test_failed_candidate_load_preserves_state_and_working_bundle(tmp_path, monkeypatch):
    state_file = tmp_path / "deployment.json"
    state_file.write_text(json.dumps({
        "schema_version": 1, "active_version": "stable-version", "previous_version": None,
    }))

    def load(self, config, requested_version=None, use_metadata_history=False):
        if requested_version == "corrupt-version":
            raise ValueError("synthetic corrupt candidate")
        return _bundle(requested_version or config["MODEL_VERSION"])

    monkeypatch.setattr(ModelService, "_load", load)
    service = ModelService({"ARTIFACT_ROOT": str(tmp_path), "MODEL_VERSION": "stable-version",
                            "MODEL_STATE_FILE": str(state_file)})
    before = state_file.read_bytes()
    with pytest.raises(ValueError):
        service.activate("corrupt-version")
    assert service.version == "stable-version"
    assert state_file.read_bytes() == before


def test_restart_recovers_to_previous_working_version(tmp_path, monkeypatch):
    state_file = tmp_path / "deployment.json"
    state_file.write_text(json.dumps({
        "schema_version": 1, "active_version": "corrupt-version",
        "previous_version": "stable-version",
    }))

    def load(self, config, requested_version=None, use_metadata_history=False):
        if requested_version == "corrupt-version":
            raise ValueError("synthetic corrupt candidate")
        return _bundle(requested_version or config["MODEL_VERSION"])

    monkeypatch.setattr(ModelService, "_load", load)
    service = ModelService({"ARTIFACT_ROOT": str(tmp_path), "MODEL_VERSION": "baseline-version",
                            "MODEL_STATE_FILE": str(state_file)})
    assert service.version == "stable-version"
    assert json.loads(state_file.read_text()) == {
        "schema_version": 1, "active_version": "stable-version",
        "previous_version": "corrupt-version",
    }


class FakeModelService:
    def __init__(self, config):
        self.active_version = "stable-version"
        self.previous_version = None

    @property
    def ready(self):
        return True

    @property
    def version(self):
        return self.active_version

    def activate(self, version):
        if version == "corrupt-version":
            raise ValueError("synthetic corrupt candidate")
        self.previous_version, self.active_version = self.active_version, version
        return version

    def rollback(self):
        if self.previous_version is None:
            raise RuntimeError("no prior version")
        self.active_version, self.previous_version = self.previous_version, self.active_version
        return self.active_version

    def predict(self, history=None):
        return {"model_version": self.active_version, "predictions": []}

    def get_metrics(self):
        return {"model_version": self.active_version}


def test_reload_endpoint_authenticates_and_keeps_version_consistent(monkeypatch, tmp_path):
    monkeypatch.setattr(flask_app_module, "ModelService", FakeModelService)
    app = create_app({"TESTING": True, "ARTIFACT_ROOT": str(tmp_path),
                      "MODEL_VERSION": "stable-version", "MODEL_STATE_FILE": str(tmp_path / "state.json"),
                      "MODEL_RELOAD_TOKEN": "synthetic-token"})
    client = app.test_client()
    assert client.post("/internal/v1/reload", json={"model_version": "candidate-version"}).status_code == 401
    headers = {"Authorization": "Bearer synthetic-token"}
    rejected = client.post("/internal/v1/reload", json={"model_version": "corrupt-version"}, headers=headers)
    assert rejected.status_code == 409
    activated = client.post("/internal/v1/reload", json={"model_version": "candidate-version"}, headers=headers)
    assert activated.status_code == 200
    assert activated.json["active_model_version"] == "candidate-version"

    health = client.get("/health").json
    prediction = client.post("/predict").json
    metrics = client.get("/metrics").json
    assert {health["model_version"], prediction["model_version"], metrics["model_version"]} == {
        "candidate-version",
    }
    rolled_back = client.post("/internal/v1/reload", json={"action": "rollback"}, headers=headers)
    assert rolled_back.status_code == 200
    assert rolled_back.json["active_model_version"] == "stable-version"


def test_reload_endpoint_stays_disabled_without_state_and_token(tmp_path):
    app = create_app({"TESTING": True, "ARTIFACT_ROOT": str(tmp_path),
                      "MODEL_VERSION": None, "MODEL_STATE_FILE": None, "MODEL_RELOAD_TOKEN": None})
    response = app.test_client().post("/internal/v1/reload", json={"model_version": "candidate-version"})
    assert response.status_code == 503
    assert response.json["error"]["code"] == "reload_unavailable"
