"""Load a trusted versioned model and produce the seven-day JSON contract."""
import argparse
import json
import re
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from .common import root, read_json, write_json, digest
from .features import make_features


def load_artifact(version, artifact_root=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", version):
        raise ValueError("Invalid model version")
    directory = Path(artifact_root or root()) / "registry" / version
    completion = read_json(directory / "complete.json")
    if completion["model_version"] != version:
        raise ValueError("Incomplete artifact")
    if completion["model_sha256"] != digest(directory / "model.joblib"):
        raise ValueError("Model artifact checksum mismatch")
    for key, filename in (("metadata_sha256", "metadata.json"),
                          ("metrics_sha256", "metrics.json"),
                          ("forecast_sha256", "forecast.json")):
        if key in completion and completion[key] != digest(directory / filename):
            raise ValueError("Model package checksum mismatch")
    metadata = read_json(directory / "metadata.json")
    if metadata["model_version"] != version or metadata["horizon"] != 7:
        raise ValueError("Incompatible artifact metadata")
    if "data_sha256" in completion and completion["data_sha256"] != metadata.get("data_sha256"):
        raise ValueError("Model data provenance checksum mismatch")
    # joblib uses pickle: load only artifacts created by this trusted pipeline.
    return joblib.load(directory / "model.joblib"), metadata


def forecast(model, metadata, data):
    features = make_features(data)
    if features.empty:
        raise ValueError("At least 31 complete daily observations required")
    origin = features.index[-1]
    if origin < pd.Timestamp(metadata["last_observed_date"]):
        raise ValueError("Forecast history predates the fitted model")
    values = np.asarray(model.predict(features[metadata["feature_order"]].tail(1)))[0]
    if values.shape != (7,) or not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Expected seven finite positive predictions")
    return {"model_version": metadata["model_version"], "currency": "USD",
            "forecast_origin_date": origin.strftime("%Y-%m-%d"),
            "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
            "predictions": [{"date": (origin + pd.Timedelta(days=day)).strftime("%Y-%m-%d"),
                             "predicted_close": float(value)}
                            for day, value in enumerate(values, 1)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    model, metadata = load_artifact(args.version)
    result = forecast(model, metadata, pd.read_csv(args.data))
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
