"""Read-only startup loading and request inference; no fetching or training."""
import copy
import json
import logging
import math
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from numbers import Real
from pathlib import Path

import numpy as np
import pandas as pd

from src.common import digest
from src.features import make_features
from src.predict import load_artifact, forecast
from src.preprocess import COLUMNS, validate_data

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERSION_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
LOG = logging.getLogger(__name__)


def strict_json(path):
    def reject_constant(value):
        raise ValueError("Nonfinite JSON number")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject_constant)


def metric_window(window):
    """Keep saved values and units; do not compute new performance claims."""
    origin = pd.Timestamp(window["origin"])
    dates = window["target_dates"]
    expected = [(origin + pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]
    if dates != expected:
        raise ValueError("Invalid evaluation dates")
    result = {"origin": window["origin"], "target_dates": dates}
    for section in ("model", "persistence"):
        values = window[section]
        for name in ("MAE", "RMSE", "MAPE"):
            value = values[name]
            try:
                finite = math.isfinite(value)
            except (OverflowError, TypeError):
                finite = False
            if isinstance(value, bool) or not isinstance(value, Real) or not finite or value < 0:
                raise ValueError("Invalid saved metric")
        result[section] = {name: values[name] for name in ("MAE", "RMSE", "MAPE")}
    return result


@dataclass(frozen=True)
class Bundle:
    model: object
    metadata: dict
    history: pd.DataFrame
    metrics: dict


class ModelService:
    def __init__(self, config):
        self.bundle = None
        self._config = dict(config)
        state_file = config.get("MODEL_STATE_FILE")
        self._state_file = Path(state_file).resolve() if state_file else None
        self._state_lock = threading.RLock()
        self.selection_policy = "pinned" if config.get("MODEL_VERSION") else "latest_complete_eligible"
        try:
            state = self._read_deployment_state() if self._state_file and self._state_file.exists() else None
            if state:
                active = state["active_version"]
                try:
                    self.bundle = self._load(self._config, active, use_metadata_history=True)
                except Exception:
                    fallback = state["previous_version"] or config.get("MODEL_VERSION")
                    if not fallback or fallback == active:
                        raise
                    self.bundle = self._load(self._config, fallback, use_metadata_history=True)
                    self._write_deployment_state(fallback, active)
                    LOG.warning("model_state_recovered active_version=%s", fallback)
            else:
                self.bundle = self._load(self._config)
        except Exception as exc:
            # Never log artifact contents, absolute paths, or serialized exceptions.
            LOG.error("model_startup_unavailable exception_type=%s", type(exc).__name__)

    def _load(self, config, requested_version=None, use_metadata_history=False):
        artifact_root = Path(config["ARTIFACT_ROOT"]).resolve()
        version = requested_version or config.get("MODEL_VERSION")
        if version is None:
            candidates = sorted((artifact_root / "registrations").glob("*.json"), reverse=True)
            version = next((p.stem for p in candidates
                            if VERSION_PATTERN.fullmatch(p.stem)
                            and (artifact_root / "registry" / p.stem / "complete.json").is_file()), None)
        if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
            raise ValueError("No eligible complete version")
        registration = strict_json(artifact_root / "registrations" / f"{version}.json")
        if registration != {"model_version": version, "stage": "eligible"}:
            raise ValueError("Model is not registered eligible")
        model, metadata = load_artifact(version, artifact_root)
        if metadata["symbol"] != "BTC-USD" or metadata["currency"] != "USD":
            raise ValueError("Unsupported artifact")
        configured = config.get("FORECAST_DATA_PATH")
        if configured and not use_metadata_history:
            path = Path(configured)
            path = path if path.is_absolute() else artifact_root / path
        else:
            path = Path(metadata["data_path"])
            path = path if path.is_absolute() else PROJECT_ROOT / path
        path = path.resolve()
        if not path.is_relative_to(artifact_root) or digest(path) != metadata["data_sha256"]:
            raise ValueError("Invalid default history provenance")
        history = validate_data(pd.read_csv(path), pd.Timestamp.now(tz="UTC"))
        if history.date.iloc[-1].strftime("%Y-%m-%d") != metadata["last_observed_date"]:
            raise ValueError("Default history does not match model origin")
        saved = strict_json(artifact_root / "registry" / version / "metrics.json")
        if saved["promotion_passed"] is not True or not saved["validation"]:
            raise ValueError("Invalid registered metrics")
        validation = [metric_window(window) for window in saved["validation"]]
        if [w["origin"] for w in validation] != sorted(w["origin"] for w in validation):
            raise ValueError("Validation windows are unordered")
        metrics = {"model_version": version, "selection_policy": self.selection_policy,
                   "units": {"MAE": "USD", "RMSE": "USD", "MAPE": "percent"},
                   "latest_validation": validation[-1], "validation": validation,
                   "held_out_test": metric_window(saved["test"]),
                   "promotion_passed": True, "evaluation_note": saved["evaluation_note"]}
        # Validate feature order, output shape, and inference before readiness.
        forecast(model, metadata, history)
        return Bundle(model, metadata, history, metrics)

    def _read_deployment_state(self):
        state = strict_json(self._state_file)
        if not isinstance(state, dict) or set(state) != {
                "schema_version", "active_version", "previous_version"} or \
                type(state.get("schema_version")) is not int or state["schema_version"] != 1:
            raise ValueError("Invalid model deployment state")
        active = state.get("active_version")
        previous = state.get("previous_version")
        if not isinstance(active, str) or not VERSION_PATTERN.fullmatch(active) or \
                (previous is not None and
                 (not isinstance(previous, str) or not VERSION_PATTERN.fullmatch(previous))):
            raise ValueError("Invalid model deployment versions")
        return state

    def _write_deployment_state(self, active_version, previous_version):
        if not self._state_file:
            raise RuntimeError("Model deployment state is not configured")
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        value = {"schema_version": 1, "active_version": active_version,
                 "previous_version": previous_version}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=self._state_file.parent,
                                             prefix=".deployment-", suffix=".tmp",
                                             delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(value, handle, separators=(",", ":"), allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._state_file)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def _synchronize(self):
        if not self._state_file or not self._state_file.exists():
            return
        with self._state_lock:
            try:
                state = self._read_deployment_state()
                current = self.bundle.metadata["model_version"] if self.bundle else None
                if state["active_version"] == current:
                    return
                bundle = self._load(self._config, state["active_version"], use_metadata_history=True)
            except Exception as exc:
                LOG.error("model_state_sync_failed exception_type=%s", type(exc).__name__)
                return
            self.bundle = bundle

    def activate(self, version):
        if not self._state_file:
            raise RuntimeError("Model deployment state is not configured")
        if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
            raise ValueError("Invalid model version")
        with self._state_lock:
            state = self._read_deployment_state() if self._state_file.exists() else None
            current = self.bundle.metadata["model_version"] if self.bundle else None
            if state and state["active_version"] == version:
                bundle = self._load(self._config, version, use_metadata_history=True)
                self.bundle = bundle
                return version
            bundle = self._load(self._config, version, use_metadata_history=True)
            previous = current
            if previous == version and state:
                previous = state["previous_version"]
            self._write_deployment_state(version, previous)
            self.bundle = bundle
            return version

    def rollback(self):
        if not self._state_file or not self._state_file.exists():
            raise RuntimeError("No previous model deployment is available")
        with self._state_lock:
            state = self._read_deployment_state()
            target = state["previous_version"]
            if target is None:
                raise RuntimeError("No previous model deployment is available")
            bundle = self._load(self._config, target, use_metadata_history=True)
            self._write_deployment_state(target, state["active_version"])
            self.bundle = bundle
            return target

    @property
    def ready(self):
        self._synchronize()
        return self.bundle is not None

    @property
    def version(self):
        self._synchronize()
        return self.bundle.metadata["model_version"] if self.bundle is not None else None

    def predict(self, history=None):
        self._synchronize()
        bundle = self.bundle
        return forecast(bundle.model, bundle.metadata, bundle.history if history is None else history)

    def get_metrics(self):
        self._synchronize()
        return copy.deepcopy(self.bundle.metrics)

    def custom_history(self, records):
        self._synchronize()
        if not isinstance(records, list) or not 31 <= len(records) <= 3660:
            raise ValueError("historical_data must contain 31 to 3660 daily OHLCV records.")
        fields = {"date", *COLUMNS}
        for row in records:
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError("Each historical record must contain date, open, high, low, close, volume.")
            if not isinstance(row["date"], str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"]):
                raise ValueError("Historical dates must use YYYY-MM-DD.")
            for name in COLUMNS:
                value = row[name]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError("OHLCV values must be finite JSON numbers.")
                try:
                    if not math.isfinite(value):
                        raise ValueError("OHLCV values must be finite JSON numbers.")
                except OverflowError:
                    raise ValueError("OHLCV number is too large.") from None
        try:
            data = validate_data(pd.DataFrame(records), pd.Timestamp.now(tz="UTC"))
            if data.date.iloc[-1] < pd.Timestamp(self.bundle.metadata["last_observed_date"]):
                raise ValueError("History predates model")
            features = make_features(data)[self.bundle.metadata["feature_order"]]
            if features.empty or features.index[-1] != data.date.iloc[-1]:
                raise ValueError("Incomplete feature window")
            # sklearn trees consume float32; reject overflow at the request boundary.
            if (np.abs(features.tail(1).to_numpy()) > np.finfo(np.float32).max).any():
                raise ValueError("Feature magnitude exceeds supported range")
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise ValueError("Historical data must be valid consecutive completed OHLCV, "
                             "ending on or after the model origin.") from exc
        return data
