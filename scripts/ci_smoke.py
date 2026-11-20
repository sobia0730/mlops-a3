"""Hosted-runner-only container check using disposable synthetic artifacts.

Never point this helper at production storage. It creates no BTC performance
evidence, downloads no market data, and never invokes training or reload routes.
"""
import argparse
import json
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4


def prepare(root):
    import joblib
    import numpy as np
    import pandas as pd
    from sklearn.dummy import DummyRegressor

    from src.common import digest
    from src.features import make_features

    version = "ci-synthetic-only"
    dates = pd.date_range(end=pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
                          - pd.Timedelta(days=1), periods=50)
    close = np.full(50, 100.0)
    history = pd.DataFrame({"date": dates, "open": close, "high": close + 1,
                            "low": close - 1, "close": close, "volume": 1000.0})
    data = root / "history.csv"
    history.to_csv(data, index=False)
    features = make_features(history)
    # Constant synthetic estimator: no forecasting training pipeline is called.
    model = DummyRegressor(strategy="constant", constant=np.full(7, 100.0))
    model.fit(features, np.full((len(features), 7), 100.0))
    directory = root / "registry" / version
    directory.mkdir(parents=True)
    joblib.dump(model, directory / "model.joblib")

    def write(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    write(directory / "metadata.json", {
        "model_version": version, "horizon": 7, "symbol": "BTC-USD", "currency": "USD",
        "feature_order": list(features.columns), "data_path": "/app/models/history.csv",
        "data_sha256": digest(data), "last_observed_date": dates[-1].strftime("%Y-%m-%d"),
    })

    def window(origin):
        return {"origin": origin.strftime("%Y-%m-%d"),
                "target_dates": [(origin + pd.Timedelta(days=i)).strftime("%Y-%m-%d")
                                 for i in range(1, 8)],
                "model": {"MAE": 0.0, "RMSE": 0.0, "MAPE": 0.0},
                "persistence": {"MAE": 0.0, "RMSE": 0.0, "MAPE": 0.0}}

    write(directory / "metrics.json", {
        "promotion_passed": True, "validation": [window(dates[-22])],
        "test": window(dates[-8]), "evaluation_note": "SYNTHETIC CI ONLY; not BTC performance.",
    })
    write(directory / "complete.json", {
        "model_version": version, "model_sha256": digest(directory / "model.joblib"),
    })
    (root / "registrations").mkdir()
    write(root / "registrations" / (version + ".json"),
          {"model_version": version, "stage": "eligible"})
    return version


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    name = "btc-ci-" + uuid4().hex
    with tempfile.TemporaryDirectory(prefix="btc-ci-") as temporary:
        root = Path(temporary)
        version = prepare(root)
        root.chmod(0o755)
        try:
            docker("run", "-d", "--name", name, "--memory", "512m", "--cpus", "1",
                   "--read-only", "--tmpfs", "/tmp:rw,nosuid,size=32m",
                   "--mount", f"type=bind,src={root.resolve()},dst=/app/models,readonly",
                   "-e", f"MODEL_VERSION={version}", "-e", "FORECAST_DATA_PATH=history.csv",
                   "-p", "127.0.0.1::5000", args.image)
            port = docker("port", name, "5000/tcp").rsplit(":", 1)[1]
            base = "http://127.0.0.1:" + port

            def request(path, body=None):
                req = urllib.request.Request(base + path, data=body,
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as response:
                    assert response.status == 200
                    return json.load(response)

            deadline = time.monotonic() + 120
            while True:
                try:
                    health = request("/health")
                    break
                except (OSError, urllib.error.URLError):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Synthetic container readiness timeout") from None
                    time.sleep(2)
            assert health["ready"] is True and health["model_version"] == version
            prediction = request("/predict", b'{"forecast_days":7}')
            assert prediction["model_version"] == version
            assert len(prediction["predictions"]) == 7
            from datetime import date, timedelta
            origin = date.fromisoformat(prediction["forecast_origin_date"])
            assert [p["date"] for p in prediction["predictions"]] == [
                (origin + timedelta(days=i)).isoformat() for i in range(1, 8)]
            assert all(p["predicted_close"] == 100.0 for p in prediction["predictions"])
            metrics = request("/metrics")
            assert metrics["model_version"] == version
            assert metrics["evaluation_note"].startswith("SYNTHETIC CI ONLY")
            assert docker("exec", name, "id", "-u") == "10001"
            print("Synthetic CI smoke passed: health, seven dates, metrics, UID 10001.")
        finally:
            # Only this helper's uniquely named disposable container is removed.
            subprocess.run(["docker", "rm", "-f", name], check=False)


if __name__ == "__main__":
    # Script execution otherwise places scripts/, rather than the repo, on sys.path.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    main()
