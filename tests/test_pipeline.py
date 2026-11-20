"""Synthetic fixtures verify mechanics, never Bitcoin forecast performance."""
import json

import numpy as np
import pandas as pd
import pytest

from src.etl_fetch import fetch_data
from src.features import make_features, make_supervised
from src.predict import forecast, load_artifact
from src.preprocess import validate_data, preprocess
from src.train_forecast import train, training_mask, scores


@pytest.fixture
def history():
    dates = pd.date_range(end=pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
                          - pd.Timedelta(days=1), periods=220)
    close = 100 + np.arange(len(dates)) * 0.2 + np.sin(np.arange(len(dates)))
    return pd.DataFrame({"date": dates, "open": close, "high": close + 2,
                         "low": close - 2, "close": close, "volume": 1000.0})


@pytest.mark.parametrize("problem", ["duplicate", "missing", "nan", "zero", "negative_volume", "high", "date"])
def test_invalid_data(history, problem):
    if problem == "duplicate":
        history = pd.concat([history, history.tail(1)])
    elif problem == "missing":
        history = history.drop(index=50)
    elif problem == "nan":
        history.loc[50, "close"] = np.nan
    elif problem == "zero":
        history.loc[50, "close"] = 0
    elif problem == "negative_volume":
        history.loc[50, "volume"] = -1
    elif problem == "high":
        history.loc[50, "high"] = 1
    else:
        history.loc[50, "date"] = pd.NaT
    with pytest.raises(ValueError):
        validate_data(history)


def test_valid_unsorted_and_partial_candle(history):
    assert validate_data(history.iloc[::-1]).date.is_monotonic_increasing
    with pytest.raises(ValueError, match="Incomplete"):
        validate_data(history, history.date.iloc[-1])


def test_features_and_targets(history):
    x, y = make_supervised(history)
    origin = x.index[15]
    indexed = history.set_index("date")
    assert x.loc[origin, "close_lag_7"] == indexed.loc[origin - pd.Timedelta(days=7), "close"]
    assert x.loc[origin, "ma_7"] == pytest.approx(indexed.close.loc[:origin].tail(7).mean())
    for day in range(1, 8):
        assert y.loc[origin, f"day_{day}"] == indexed.loc[origin + pd.Timedelta(days=day), "close"]


def test_future_changes_do_not_change_features(history):
    origin = history.date.iloc[100]
    expected = make_features(history).loc[:origin]
    changed = history.copy()
    changed.loc[changed.date > origin, ["open", "high", "low", "close"]] *= 10
    pd.testing.assert_frame_equal(expected, make_features(changed).loc[:origin])


def test_split_has_no_future_training_labels(history):
    x, _ = make_supervised(history)
    origin = history.date.iloc[-8]
    selected = x.index[training_mask(x.index, origin)]
    assert (selected + pd.Timedelta(days=7) <= origin).all()
    assert selected[-1] == origin - pd.Timedelta(days=7)


def test_end_to_end_artifact_and_dates(history, tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path / "models"))
    path = tmp_path / "history.csv"
    history.to_csv(path, index=False)
    directory = train(path, trees=5)
    model, metadata = load_artifact(directory.name)
    result = forecast(model, metadata, history)
    stored = json.loads((directory / "forecast.json").read_text())
    assert [p["date"] for p in result["predictions"]] == [p["date"] for p in stored["predictions"]]
    np.testing.assert_allclose([p["predicted_close"] for p in result["predictions"]],
                               [p["predicted_close"] for p in stored["predictions"]], rtol=1e-12)
    assert len(result["predictions"]) == 7
    for day, prediction in enumerate(result["predictions"], 1):
        assert prediction["date"] == (history.date.iloc[-1] + pd.Timedelta(days=day)).strftime("%Y-%m-%d")
        assert prediction["predicted_close"] > 0
    metrics = json.loads((directory / "metrics.json").read_text())
    assert metrics["test"]["target_dates"] == history.date.tail(7).dt.strftime("%Y-%m-%d").tolist()
    with pytest.raises(ValueError):
        load_artifact("../escape")


def test_metrics():
    result = scores([[100, 200]], [[110, 180]])
    assert result["MAE"] == 15
    assert result["RMSE"] == pytest.approx(np.sqrt(250))
    assert result["MAPE"] == 10


def test_fetch_and_process_without_network(history, tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    provider = history.set_index("date").rename(columns=str.title)
    # Simulate a provider returning today's unfinished candle too.
    extra = provider.tail(1).copy()
    extra.index = extra.index + pd.Timedelta(days=1)
    provider = pd.concat([provider, extra])
    raw = fetch_data(downloader=lambda *a, **kw: provider, attempts=1)
    processed = preprocess(raw)
    assert len(pd.read_csv(processed)) == len(history)


def test_source_failure_does_not_create_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    with pytest.raises(RuntimeError, match="no data"):
        fetch_data(downloader=lambda *a, **kw: pd.DataFrame(), attempts=1)
    assert not (tmp_path / "data").exists()
