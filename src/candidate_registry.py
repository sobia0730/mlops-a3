"""Validate and immutably publish eligible candidates into the serving registry."""
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

import pandas as pd

from .common import digest
from .predict import forecast, load_artifact
from .preprocess import validate_data
from app.model_service import metric_window

_MODEL_FILES = ("model.joblib", "metadata.json", "metrics.json", "forecast.json", "complete.json")
_REGISTRATION = {"stage": "eligible"}
_VERSION_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


class CandidateRejected(ValueError):
    """Candidate failed validation or the existing promotion gate."""


def _read_json(path):
    def reject_constant(value):
        raise ValueError(f"Nonfinite JSON number: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject_constant)


def _write_json_new(path, value):
    with Path(path).open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, allow_nan=False)


def _atomic_json(path, value):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".candidate-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _validate_candidate(candidate_dir, allowed_root):
    candidate_dir = Path(candidate_dir).resolve()
    allowed_root = Path(allowed_root).resolve()
    if not candidate_dir.is_relative_to(allowed_root) or not candidate_dir.is_dir():
        raise CandidateRejected("Candidate is outside the isolated pipeline run")
    if any(path.is_symlink() for path in candidate_dir.iterdir()):
        raise CandidateRejected("Candidate contains a symbolic link")
    if {path.name for path in candidate_dir.iterdir()} != set(_MODEL_FILES):
        raise CandidateRejected("Candidate is incomplete or contains unexpected files")

    version = candidate_dir.name
    if not _VERSION_PATTERN.fullmatch(version):
        raise CandidateRejected("Candidate version is invalid")
    metadata = _read_json(candidate_dir / "metadata.json")
    metrics = _read_json(candidate_dir / "metrics.json")
    completion = _read_json(candidate_dir / "complete.json")
    if metadata.get("model_version") != version or metadata.get("horizon") != 7:
        raise CandidateRejected("Candidate metadata is incompatible")
    if metadata.get("symbol") != "BTC-USD" or metadata.get("currency") != "USD":
        raise CandidateRejected("Candidate symbol or currency is unsupported")
    feature_order = metadata.get("feature_order")
    if not isinstance(feature_order, list) or not feature_order or \
            any(not isinstance(name, str) or not name for name in feature_order) or \
            len(set(feature_order)) != len(feature_order):
        raise CandidateRejected("Candidate feature order is invalid")
    if completion.get("model_version") != version or \
            completion.get("model_sha256") != digest(candidate_dir / "model.joblib"):
        raise CandidateRejected("Candidate completion checksum is invalid")
    if metrics.get("promotion_passed") is not True:
        raise CandidateRejected("Candidate did not pass the existing promotion gate")
    candidate_root = candidate_dir.parents[1]
    try:
        registration = _read_json(candidate_root / "registrations" / f"{version}.json")
    except (OSError, ValueError) as exc:
        raise CandidateRejected("Candidate training registration is missing or invalid") from exc
    if registration != {"model_version": version, **_REGISTRATION}:
        raise CandidateRejected("Candidate is not registered eligible by the training gate")
    ratio = metrics.get("promotion_max_mae_ratio")
    try:
        finite_ratio = math.isfinite(ratio)
    except (TypeError, OverflowError):
        finite_ratio = False
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or \
            not finite_ratio or ratio <= 0:
        raise CandidateRejected("Candidate promotion provenance is invalid")
    validation = metrics.get("validation")
    try:
        if not isinstance(validation, list) or len(validation) != 3:
            raise CandidateRejected("Candidate validation evidence is incomplete")
        validated_windows = [metric_window(window) for window in validation]
        if [window["origin"] for window in validated_windows] != \
                sorted(window["origin"] for window in validated_windows):
            raise CandidateRejected("Candidate validation evidence is unordered")
        metric_window(metrics["test"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, CandidateRejected):
            raise
        raise CandidateRejected("Candidate evaluation evidence is invalid") from exc
    if not isinstance(metrics.get("evaluation_note"), str) or not metrics["evaluation_note"]:
        raise CandidateRejected("Candidate evaluation provenance is incomplete")

    try:
        source_data = Path(metadata["data_path"]).resolve()
    except (KeyError, TypeError) as exc:
        raise CandidateRejected("Candidate training data provenance is invalid") from exc
    if not source_data.is_relative_to(allowed_root) or not source_data.is_file() or \
            digest(source_data) != metadata.get("data_sha256"):
        raise CandidateRejected("Candidate training data provenance is invalid")
    data = validate_data(pd.read_csv(source_data), pd.Timestamp.now(tz="UTC"))
    if data.date.iloc[-1].strftime("%Y-%m-%d") != metadata.get("last_observed_date"):
        raise CandidateRejected("Candidate data origin does not match its metadata")

    try:
        model, loaded_metadata = load_artifact(version, candidate_root)
        forecast_result = forecast(model, loaded_metadata, data)
        saved_forecast = _read_json(candidate_dir / "forecast.json")
    except Exception as exc:
        raise CandidateRejected("Candidate cannot be loaded or evaluated") from exc
    predictions = forecast_result.get("predictions")
    saved_predictions = saved_forecast.get("predictions") if isinstance(saved_forecast, dict) else None
    if forecast_result.get("model_version") != version or \
            not isinstance(saved_predictions, list) or len(saved_predictions) != 7 or \
            any(not isinstance(item, dict) for item in saved_predictions) or \
            len(predictions) != 7:
        raise CandidateRejected("Candidate forecast does not match its saved artifact")
    for expected, saved in zip(predictions, saved_predictions):
        expected_close = expected.get("predicted_close")
        saved_close = saved.get("predicted_close")
        try:
            matches = math.isfinite(expected_close) and math.isfinite(saved_close) and \
                expected_close > 0 and saved_close > 0 and \
                math.isclose(expected_close, saved_close, rel_tol=1e-12, abs_tol=1e-12)
        except (TypeError, OverflowError):
            matches = False
        if expected.get("date") != saved.get("date") or not matches:
            raise CandidateRejected("Candidate forecast does not match its saved artifact")
    return version, metadata, metrics, source_data


def _verify_published(artifact_root, version):
    artifact_root = Path(artifact_root).resolve()
    directory = artifact_root / "registry" / version
    completion = _read_json(directory / "complete.json")
    checksums = {
        "model_sha256": directory / "model.joblib",
        "metadata_sha256": directory / "metadata.json",
        "metrics_sha256": directory / "metrics.json",
        "forecast_sha256": directory / "forecast.json",
    }
    if completion.get("model_version") != version:
        raise CandidateRejected("Published candidate version is invalid")
    for key, path in checksums.items():
        if completion.get(key) != digest(path):
            raise CandidateRejected("Published candidate checksum is invalid")
    metadata = _read_json(directory / "metadata.json")
    if metadata.get("symbol") != "BTC-USD" or metadata.get("currency") != "USD":
        raise CandidateRejected("Published candidate symbol or currency is unsupported")
    data_path = Path(metadata["data_path"]).resolve()
    if not data_path.is_relative_to(artifact_root) or not data_path.is_file() or \
            completion.get("data_sha256") != digest(data_path) or \
            metadata.get("data_sha256") != digest(data_path):
        raise CandidateRejected("Published data provenance is invalid")
    metrics = _read_json(directory / "metrics.json")
    if metrics.get("promotion_passed") is not True:
        raise CandidateRejected("Published candidate did not pass the quality gate")
    if not isinstance(metrics.get("evaluation_note"), str) or not metrics["evaluation_note"]:
        raise CandidateRejected("Published evaluation provenance is incomplete")
    validation = metrics.get("validation")
    if not isinstance(validation, list) or len(validation) != 3:
        raise CandidateRejected("Published evaluation evidence is incomplete")
    validated_windows = [metric_window(window) for window in validation]
    if [window["origin"] for window in validated_windows] != \
            sorted(window["origin"] for window in validated_windows):
        raise CandidateRejected("Published validation evidence is unordered")
    metric_window(metrics["test"])
    model, loaded_metadata = load_artifact(version, artifact_root)
    data = validate_data(pd.read_csv(data_path), pd.Timestamp.now(tz="UTC"))
    if data.date.iloc[-1].strftime("%Y-%m-%d") != loaded_metadata.get("last_observed_date"):
        raise CandidateRejected("Published data origin does not match model metadata")
    forecast(model, loaded_metadata, data)
    registration_path = artifact_root / "registrations" / f"{version}.json"
    if registration_path.exists() and _read_json(registration_path) != {
            "model_version": version, **_REGISTRATION}:
        raise CandidateRejected("Published candidate registration is invalid")
    return {
        "model_version": version,
        "registry": directory.relative_to(artifact_root).as_posix(),
        "data": data_path.relative_to(artifact_root).as_posix(),
        "checksums": {key: completion[key] for key in completion
                      if key.endswith("_sha256")},
        "registered": registration_path.exists(),
    }


def publish_candidate(candidate_dir, allowed_root, artifact_root):
    version, source_metadata, _, source_data = _validate_candidate(
        candidate_dir, allowed_root)
    artifact_root = Path(artifact_root).resolve()
    registry_root = artifact_root / "registry"
    processed_root = artifact_root / "data" / "processed"
    registration_root = artifact_root / "registrations"
    registry_root.mkdir(parents=True, exist_ok=True)
    processed_root.mkdir(parents=True, exist_ok=True)
    registration_root.mkdir(parents=True, exist_ok=True)
    destination = registry_root / version
    data_directory = processed_root / version
    registration = registration_root / f"{version}.json"

    if destination.exists():
        if data_directory.exists():
            published = _verify_published(artifact_root, version)
            if digest(destination / "model.joblib") != digest(Path(candidate_dir) / "model.joblib") or \
                    digest(destination / "metrics.json") != digest(Path(candidate_dir) / "metrics.json"):
                raise CandidateRejected("Existing version conflicts with this candidate")
            if not registration.exists():
                _write_json_new(registration, {"model_version": version, **_REGISTRATION})
                return _verify_published(artifact_root, version)
            return published
        raise CandidateRejected("An incomplete artifact already uses this version")
    if registration.exists():
        raise CandidateRejected("An existing artifact conflicts with this version")

    data_stage = processed_root / f".{version}-{uuid4().hex}"
    registry_stage = registry_root / f".{version}-{uuid4().hex}"
    try:
        if data_directory.exists():
            published_data = data_directory / "btc_usd_daily.csv"
            if {path.name for path in data_directory.iterdir()} != {"btc_usd_daily.csv"} or \
                    not published_data.is_file() or \
                    digest(published_data) != source_metadata["data_sha256"]:
                raise CandidateRejected("Existing published data conflicts with this candidate")
        else:
            data_stage.mkdir()
            published_data = data_stage / "btc_usd_daily.csv"
            shutil.copyfile(source_data, published_data)
            if digest(published_data) != source_metadata["data_sha256"]:
                raise CandidateRejected("Published data checksum mismatch")

        shutil.copytree(candidate_dir, registry_stage)
        published_metadata = dict(source_metadata)
        published_metadata["source_data_path"] = source_metadata["data_path"]
        published_metadata["data_path"] = str((data_directory / "btc_usd_daily.csv").resolve())
        _atomic_json(registry_stage / "metadata.json", published_metadata)
        completion = {
            "model_version": version,
            "model_sha256": digest(registry_stage / "model.joblib"),
            "metadata_sha256": digest(registry_stage / "metadata.json"),
            "metrics_sha256": digest(registry_stage / "metrics.json"),
            "forecast_sha256": digest(registry_stage / "forecast.json"),
            "data_sha256": digest(published_data),
        }
        _atomic_json(registry_stage / "complete.json", completion)
        if data_stage.exists():
            os.replace(data_stage, data_directory)
        os.replace(registry_stage, destination)
    finally:
        if data_stage.exists():
            shutil.rmtree(data_stage)
        if registry_stage.exists():
            shutil.rmtree(registry_stage)

    _verify_published(artifact_root, version)
    _write_json_new(registration, {"model_version": version, **_REGISTRATION})
    return _verify_published(artifact_root, version)
