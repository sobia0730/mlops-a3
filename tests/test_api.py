"""Flask contracts against isolated synthetic Phase 1 artifacts."""
import json
import shutil
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from app.app import create_app
from app import model_service
from src.train_forecast import train


@pytest.fixture(scope="module")
def artifact(tmp_path_factory):
    directory = tmp_path_factory.mktemp("api-artifacts")
    dates = pd.date_range(end=pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
                          - pd.Timedelta(days=1), periods=220)
    close = 100 + np.arange(220) * 0.2 + np.sin(np.arange(220))
    history = pd.DataFrame({"date": dates, "open": close, "high": close + 2,
                            "low": close - 2, "close": close, "volume": 1000.0})
    data_path = directory / "history.csv"
    history.to_csv(data_path, index=False)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ARTIFACT_ROOT", str(directory))
        model_path = train(data_path, trees=5)
    version = model_path.name
    # Synthetic training may fail its baseline gate. Explicit fixture eligibility
    # is only for API isolation and is never real model performance evidence.
    registration = directory / "registrations" / f"{version}.json"
    registration.parent.mkdir(exist_ok=True)
    registration.write_text(json.dumps({"model_version": version, "stage": "eligible"}))
    metrics_path = model_path / "metrics.json"
    saved = json.loads(metrics_path.read_text())
    saved["promotion_passed"] = True
    metrics_path.write_text(json.dumps(saved))
    return directory, version, history, saved


@pytest.fixture
def api(artifact):
    directory, version, _, _ = artifact
    return create_app({"TESTING": True, "ARTIFACT_ROOT": str(directory),
                       "MODEL_VERSION": version, "FORECAST_DATA_PATH": "history.csv"})


def records(history):
    data = history.tail(31).copy()
    data["date"] = data.date.dt.strftime("%Y-%m-%d")
    return data.to_dict("records")


def test_health_metrics_and_version(api, artifact):
    client = api.test_client()
    health = client.get("/health")
    metrics = client.get("/metrics")
    prediction = client.post("/predict")
    version = artifact[1]
    assert health.status_code == metrics.status_code == prediction.status_code == 200
    assert health.json["ready"] is True and health.json["status"] == "ok"
    assert health.json["uptime_seconds"] >= 0
    assert {r.json["model_version"] for r in (health, metrics, prediction)} == {version}
    assert metrics.json["latest_validation"]["model"] == artifact[3]["validation"][-1]["model"]
    assert metrics.json["held_out_test"]["model"] == artifact[3]["test"]["model"]
    assert metrics.json["units"] == {"MAE": "USD", "RMSE": "USD", "MAPE": "percent"}


@pytest.mark.parametrize("payload", [None, {}, {"forecast_days": 7}])
def test_default_prediction(api, artifact, payload):
    client = api.test_client()
    response = client.post("/predict") if payload is None else client.post("/predict", json=payload)
    assert response.status_code == 200
    result = response.json
    assert len(result["predictions"]) == 7 and result["currency"] == "USD"
    origin = artifact[2].date.iloc[-1]
    assert result["forecast_origin_date"] == origin.strftime("%Y-%m-%d")
    assert [p["date"] for p in result["predictions"]] == [
        (origin + pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]
    assert all(np.isfinite(p["predicted_close"]) and p["predicted_close"] > 0 for p in result["predictions"])


@pytest.mark.parametrize("body", ["null", "[]", "7", '"text"', "{", '{"forecast_days":NaN}',
                                  '{"forecast_days":7,"forecast_days":3}'])
def test_invalid_json(api, body):
    response = api.test_client().post("/predict", data=body, content_type="application/json")
    assert response.status_code == 400
    assert "error" in response.json


@pytest.mark.parametrize("payload", [{"forecast_days": n} for n in [0, 3, 8, 7.0, "7", True, None]]
                         + [{"model_path": "secret"}, {"historical_data": None}])
def test_invalid_parameters(api, payload):
    assert api.test_client().post("/predict", json=payload).status_code == 400


def test_media_size_routes_and_methods(api):
    client = api.test_client()
    assert client.post("/predict", data="{}", content_type="text/plain").status_code == 415
    api.config["MAX_CONTENT_LENGTH"] = 32
    assert client.post("/predict", data=" " * 33, content_type="application/json").status_code == 413
    assert client.get("/unknown").status_code == 404
    wrong_method = client.get("/predict")
    assert wrong_method.status_code == 405 and "POST" in wrong_method.headers["Allow"]
    assert client.get("/metrics?version=other").status_code == 400


def test_custom_history(api, artifact):
    client = api.test_client()
    before = client.post("/predict").json
    response = client.post("/predict", json={"historical_data": records(artifact[2]), "forecast_days": 7})
    assert response.status_code == 200
    np.testing.assert_allclose([p["predicted_close"] for p in response.json["predictions"]],
                               [p["predicted_close"] for p in before["predictions"]], rtol=1e-12)
    assert client.get("/metrics").json["latest_validation"]["model"] == artifact[3]["validation"][-1]["model"]


@pytest.mark.parametrize("problem", ["short", "long", "duplicate", "gap", "null", "zero", "bool",
                                     "string", "fields", "current", "old", "date", "overflow", "range"])
def test_bad_custom_history(api, artifact, problem):
    data = records(artifact[2])
    if problem == "short":
        data.pop()
    elif problem == "long":
        data *= 119
    elif problem == "duplicate":
        data[-1]["date"] = data[-2]["date"]
    elif problem == "gap":
        data[5]["date"] = "2000-01-01"
    elif problem == "null":
        data[0]["close"] = None
    elif problem == "zero":
        data[0]["close"] = 0
    elif problem == "bool":
        data[0]["volume"] = True
    elif problem == "string":
        data[0]["close"] = "100"
    elif problem == "fields":
        data[0]["extra"] = 1
    elif problem == "current":
        for row in data:
            row["date"] = (pd.Timestamp(row["date"]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    elif problem == "old":
        for row in data:
            row["date"] = (pd.Timestamp(row["date"]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    elif problem == "date":
        data[0]["date"] = "bad-date"
    elif problem == "overflow":
        data[0]["close"] = 10 ** 400
    else:
        data[-1]["volume"] = 1e100
    assert api.test_client().post("/predict", json={"historical_data": data}).status_code == 400


@pytest.mark.parametrize("problem", ["no_registration", "not_eligible", "no_completion", "no_model",
                                     "checksum", "metadata", "no_metrics", "metrics", "no_history", "history"])
def test_unavailable_artifacts(artifact, tmp_path, problem):
    source, version, _, _ = artifact
    directory = tmp_path / "copy"
    shutil.copytree(source, directory)
    model_dir = directory / "registry" / version
    registration = directory / "registrations" / f"{version}.json"
    if problem == "no_registration":
        registration.unlink()
    elif problem == "not_eligible":
        registration.write_text("{}")
    elif problem == "no_completion":
        (model_dir / "complete.json").unlink()
    elif problem == "no_model":
        (model_dir / "model.joblib").unlink()
    elif problem == "checksum":
        (model_dir / "model.joblib").write_bytes(b"corrupted")
    elif problem == "metadata":
        (model_dir / "metadata.json").write_text("{}")
    elif problem == "no_metrics":
        (model_dir / "metrics.json").unlink()
    elif problem == "metrics":
        (model_dir / "metrics.json").write_text('{"validation":NaN}')
    elif problem == "no_history":
        (directory / "history.csv").unlink()
    else:
        (directory / "history.csv").write_text("invalid")
    app = create_app({"TESTING": True, "ARTIFACT_ROOT": directory,
                      "MODEL_VERSION": version, "FORECAST_DATA_PATH": "history.csv"})
    client = app.test_client()
    for endpoint, method in [("/health", client.get), ("/metrics", client.get), ("/predict", client.post)]:
        response = method(endpoint)
        assert response.status_code == 503
        assert str(directory) not in response.get_data(as_text=True)
    assert client.get("/health").json["ready"] is False
    assert client.get("/health").json["model_version"] is None


def test_auto_selection_skips_unfinished_and_loads_once(artifact, tmp_path, monkeypatch):
    source, version, _, _ = artifact
    directory = tmp_path / "copy"
    shutil.copytree(source, directory)
    (directory / "registrations" / "20990101T000000Z-aaaaaaaa.json").write_text("{}")
    loader = Mock(wraps=model_service.load_artifact)
    monkeypatch.setattr(model_service, "load_artifact", loader)
    app = create_app({"TESTING": True, "ARTIFACT_ROOT": directory,
                      "MODEL_VERSION": None, "FORECAST_DATA_PATH": "history.csv"})
    client = app.test_client()
    assert client.get("/health").json["model_version"] == version
    for _ in range(3):
        assert client.post("/predict").status_code == 200
        assert client.get("/metrics").status_code == 200
    assert loader.call_count == 1


def test_no_training_or_fetching(api, monkeypatch):
    import src.etl_fetch as etl
    import src.train_forecast as training
    import yfinance
    from sklearn.ensemble import RandomForestRegressor
    forbidden = Mock(side_effect=AssertionError("Unexpected training or network"))
    monkeypatch.setattr(training, "train", forbidden)
    monkeypatch.setattr(etl, "fetch_data", forbidden)
    monkeypatch.setattr(yfinance, "download", forbidden)
    monkeypatch.setattr(RandomForestRegressor, "fit", forbidden)
    assert api.test_client().post("/predict").status_code == 200
    assert not forbidden.called


def test_safe_internal_error(api, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise RuntimeError("SECRET C:/private/model.joblib")
    monkeypatch.setattr(api.extensions["model_service"], "predict", fail)
    response = api.test_client().post("/predict")
    assert response.status_code == 500
    assert response.json["error"]["code"] == "internal_error"
    assert response.headers["X-Request-ID"] == response.json["error"]["request_id"]
    assert "SECRET" not in response.get_data(as_text=True)
    assert "SECRET" not in caplog.text
