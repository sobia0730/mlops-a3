"""Chronological validation, latest-seven-day test, and immutable RF artifacts."""
import argparse
import os
import platform

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor

from .common import root, run_id, write_json, digest
from .features import make_supervised, HORIZON
from .predict import forecast
from .preprocess import validate_data


def scores(actual, predicted):
    actual, predicted = np.asarray(actual), np.asarray(predicted)
    error = predicted - actual
    return {"MAE": float(np.abs(error).mean()),
            "RMSE": float(np.sqrt(np.square(error).mean())),
            "MAPE": float((np.abs(error) / actual).mean() * 100)}


def training_mask(origins, forecast_origin):
    return origins + pd.Timedelta(days=HORIZON) <= forecast_origin


def new_model(trees=100):
    return RandomForestRegressor(n_estimators=trees, max_depth=10,
                                 min_samples_leaf=2, random_state=42, n_jobs=2)


def evaluate_origin(x, y, origin, trees=100):
    mask = training_mask(x.index, origin)
    if mask.sum() < 60 or origin not in x.index:
        raise ValueError("Insufficient history for chronological evaluation")
    model = new_model(trees).fit(x.loc[mask], y.loc[mask])
    actual = y.loc[[origin]].to_numpy()
    predicted = model.predict(x.loc[[origin]])
    baseline = np.full((1, 7), x.loc[origin, "close"])
    return {"origin": origin.strftime("%Y-%m-%d"),
            "training_samples": int(mask.sum()),
            "last_training_target": (x.index[mask][-1] + pd.Timedelta(days=7)).strftime("%Y-%m-%d"),
            "target_dates": [(origin + pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)],
            "actual": actual[0].tolist(), "predicted": predicted[0].tolist(),
            "model": scores(actual, predicted), "persistence": scores(actual, baseline)}


def train(data_path, trees=100):
    data = validate_data(pd.read_csv(data_path), pd.Timestamp.now(tz="UTC"))
    age = (pd.Timestamp.now(tz="UTC").tz_localize(None).normalize() - data.date.iloc[-1]).days
    if age > int(os.environ.get("MAX_DATA_AGE_DAYS", "2")):
        raise ValueError("Training data is stale; refetch or explicitly configure MAX_DATA_AGE_DAYS")
    x, y = make_supervised(data)
    if len(x) < 100:
        raise ValueError("At least 100 complete labeled origins required")
    test_origin = data.date.iloc[-1] - pd.Timedelta(days=7)
    validation = [evaluate_origin(x, y, test_origin - pd.Timedelta(days=7 * i), trees)
                  for i in (3, 2, 1)]
    test = evaluate_origin(x, y, test_origin, trees)
    ratio = float(os.environ.get("PROMOTION_MAX_MAE_RATIO", "1.0"))
    if not np.isfinite(ratio) or ratio <= 0:
        raise ValueError("PROMOTION_MAX_MAE_RATIO must be finite and positive")
    # Gate on earlier validation only; test is untouched evidence, not selection.
    passes = np.mean([v["model"]["MAE"] for v in validation]) <= ratio * np.mean(
        [v["persistence"]["MAE"] for v in validation])
    version = run_id()
    model = new_model(trees).fit(x, y)
    metadata = {"model_version": version, "algorithm": "RandomForestRegressor",
                "horizon": 7, "feature_order": list(x.columns), "symbol": "BTC-USD",
                "currency": "USD", "created_at": pd.Timestamp.now(tz="UTC").isoformat(),
                "first_observed_date": data.date.iloc[0].strftime("%Y-%m-%d"),
                "last_observed_date": data.date.iloc[-1].strftime("%Y-%m-%d"),
                "last_training_origin": x.index[-1].strftime("%Y-%m-%d"),
                "training_samples": len(x), "data_sha256": digest(data_path),
                "data_path": str(data_path), "parameters": model.get_params(),
                "versions": {"python": platform.python_version(), "numpy": np.__version__,
                             "pandas": pd.__version__, "scikit-learn": sklearn.__version__,
                             "joblib": joblib.__version__}}
    result = forecast(model, metadata, data)
    directory = root() / "registry" / version
    directory.mkdir(parents=True, exist_ok=False)
    joblib.dump(model, directory / "model.joblib")
    metrics = {"validation": validation, "test": test, "promotion_passed": bool(passes),
               "promotion_max_mae_ratio": ratio,
               "evaluation_note": "Holdout metrics use earlier fits; saved model is refit on all labeled history."}
    write_json(directory / "metadata.json", metadata)
    write_json(directory / "metrics.json", metrics)
    write_json(directory / "forecast.json", result)
    # Unique immutable registration: never overwrite existing user files or pointers.
    if passes:
        write_json(root() / "registrations" / f"{version}.json", {"model_version": version, "stage": "eligible"})
    write_json(directory / "complete.json", {"model_version": version,
               "model_sha256": digest(directory / "model.joblib")})
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    args = parser.parse_args()
    print(train(args.data))


if __name__ == "__main__":
    main()
