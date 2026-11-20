"""Pipeline stages with isolated durable manifests and lazy ML imports.

The internal worker is the production caller. Stage artifacts remain isolated
until the candidate registration step validates and publishes them.
"""
import copy
import json
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from dags.btc_pipeline_contract import (
    PhaseOneDisabled, fingerprint, utc_timestamp, validate_run_context,
)
from .common import digest

LOG = logging.getLogger(__name__)
_ENVIRONMENT_LOCK = threading.RLock()


class RunConflict(RuntimeError):
    """Run inputs, outputs or durable state do not agree; fail closed."""


class RunBusy(RuntimeError):
    """A run is locked; stale locks require inspection, never automatic deletion."""


def _read_json(path):
    def reject(value):
        raise ValueError("Nonfinite JSON number")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject)


def _atomic_json(path, value):
    # Atomic replacement is limited to this wrapper's own manifest, not artifacts.
    encoded = json.dumps(value, indent=2, allow_nan=False)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".manifest-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()  # Only this call's temporary file.


@contextmanager
def _artifact_environment(path):
    # Legacy functions resolve ARTIFACT_ROOT dynamically. Serialize temporary env
    # changes within this process; future jobs must use separate processes.
    with _ENVIRONMENT_LOCK:
        previous = os.environ.get("ARTIFACT_ROOT")
        os.environ["ARTIFACT_ROOT"] = str(path)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop("ARTIFACT_ROOT", None)
            else:
                os.environ["ARTIFACT_ROOT"] = previous


def existing_training_adapter(data_path, trees=100):
    """Lazy adapter to the existing trainer; worker dispatch is allow-listed."""
    from .train_forecast import train
    return train(data_path, trees=trees)


class PipelineRun:
    def __init__(self, store, context, clock=None):
        self.context = validate_run_context(context)
        self.base = Path(store).resolve()
        # Compact folder names stay below legacy Windows path limits. The full
        # 256-bit key/context is retained and checked in the manifest, so a folder
        # prefix collision fails closed rather than sharing another run's state.
        self.directory = self.base / "pipeline_runs" / self.context["run_key"][:24]
        self.manifest_path = self.directory / "manifest.json"
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @contextmanager
    def _locked(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = self.directory / ".run.lock"
        token = uuid4().hex
        try:
            with lock.open("x", encoding="utf-8") as handle:
                handle.write(token)
        except FileExistsError as exc:
            raise RunBusy("Run is locked; inspect before retrying") from exc
        try:
            yield
        finally:
            if lock.exists() and lock.read_text(encoding="utf-8") == token:
                lock.unlink()  # Never clear another caller's lock or stale locks.

    def _state(self):
        if not self.manifest_path.exists():
            state = {"schema_version": 1, "context": self.context, "steps": {}}
            _atomic_json(self.manifest_path, state)
            return state
        state = _read_json(self.manifest_path)
        if state.get("schema_version") != 1 or state.get("context") != self.context:
            raise RunConflict("Stored run context differs; cutoff/identity cannot change on retry")
        if not isinstance(state.get("steps"), dict):
            raise RunConflict("Invalid manifest steps")
        return state

    def initialize(self):
        with self._locked():
            self._state()
        return self.reference()

    def reference(self, stage=None):
        return {"schema_version": 1, "run_key": self.context["run_key"],
                "cutoff": self.context["cutoff"], "stage": stage,
                "manifest": str(self.manifest_path.relative_to(self.base).as_posix())}

    def _path(self, relative):
        path = (self.directory / relative).resolve()
        if not path.is_relative_to(self.directory):
            raise RunConflict("Artifact path escapes this run")
        return path

    def _files(self, paths):
        result = []
        for path in paths:
            path = Path(path).resolve()
            if not path.is_relative_to(self.directory) or not path.is_file():
                raise RunConflict("Outputs must be files inside this isolated run")
            result.append({"path": path.relative_to(self.directory).as_posix(), "sha256": digest(path)})
        if not result:
            raise RunConflict("A completed stage must have verified outputs")
        return result

    def _verify(self, record):
        if record.get("status") != "completed" or not record.get("files"):
            raise RunConflict("Upstream stage is not complete")
        for item in record["files"]:
            path = self._path(item["path"])
            if not path.is_file() or digest(path) != item["sha256"]:
                raise RunConflict("Committed output is missing or has changed")

    def _upstream(self, stage):
        if not self.manifest_path.is_file():
            raise RunConflict("Run has no completed upstream stage")
        record = self._state()["steps"].get(stage, {})
        self._verify(record)
        return record

    def details(self, stage):
        with self._locked():
            return copy.deepcopy(self._upstream(stage))

    def _execute(self, stage, parameters, operation):
        with self._locked():
            state = self._state()
            signature = fingerprint(parameters)
            previous = state["steps"].get(stage)
            if previous and previous["input_sha256"] != signature:
                raise RunConflict("Stage inputs changed within the same run")
            if previous and previous["status"] == "completed":
                self._verify(previous)
                LOG.info("pipeline stage=%s run_key=%s cached=true", stage, self.context["run_key"])
                return self.reference(stage)
            attempt = self.directory / "a" / (stage[:2] + "-" + uuid4().hex[:16])
            attempt.mkdir(parents=True, exist_ok=False)
            record = {"status": "running", "input_sha256": signature,
                      "attempt_count": previous["attempt_count"] + 1 if previous else 1,
                      "attempt": attempt.relative_to(self.directory).as_posix()}
            state["steps"][stage] = record
            _atomic_json(self.manifest_path, state)
            try:
                paths, summary = operation(attempt)
                record.update(status="completed", files=self._files(paths), summary=summary)
                _atomic_json(self.manifest_path, state)
            except Exception as exc:
                record.update(status="failed", error_type=type(exc).__name__)
                _atomic_json(self.manifest_path, state)
                LOG.warning("pipeline stage=%s run_key=%s status=failed error_type=%s",
                            stage, self.context["run_key"], type(exc).__name__)
                raise
            LOG.info("pipeline stage=%s run_key=%s status=completed", stage, self.context["run_key"])
            return self.reference(stage)

    def fetch(self, start="2015-01-01", fetcher=None):
        cutoff = utc_timestamp(self.context["cutoff"])
        if cutoff > utc_timestamp(self.clock()).replace(hour=0, minute=0, second=0, microsecond=0):
            raise ValueError("Completed-candle cutoff cannot be in the future")

        def operation(attempt):
            from .etl_fetch import fetch_data
            with _artifact_environment(attempt):
                path = Path((fetcher or fetch_data)(start=start, attempts=1, now=cutoff))
            paths = [path]
            if (path.parent / "metadata.json").is_file():
                paths.append(path.parent / "metadata.json")
            self._files(paths)
            return paths, {"raw": path.relative_to(self.directory).as_posix(), "source": "BTC-USD"}
        return self._execute("fetch", {"start": start, "cutoff": self.context["cutoff"]}, operation)

    def validate_preprocess(self):
        raw = self._upstream("fetch")
        raw_path = self._path(raw["summary"]["raw"])

        def operation(attempt):
            import pandas as pd
            from .preprocess import preprocess, validate_data
            data = validate_data(pd.read_csv(raw_path), self.context["cutoff"])
            expected = (utc_timestamp(self.context["cutoff"]) - timedelta(days=1)).date().isoformat()
            if data.date.iloc[-1].strftime("%Y-%m-%d") != expected:
                raise ValueError("Latest expected completed candle is unavailable")
            with _artifact_environment(attempt):
                path = preprocess(raw_path)
            return [path, path.parent / "metadata.json"], {
                "processed": path.relative_to(self.directory).as_posix(), "rows": len(data),
                "last_observed_date": expected}
        return self._execute("validate_preprocess", {"raw_files": raw["files"],
                             "cutoff": self.context["cutoff"]}, operation)

    def engineer_features(self):
        processed = self._upstream("validate_preprocess")
        path = self._path(processed["summary"]["processed"])

        def operation(attempt):
            import pandas as pd
            from .features import make_features, make_supervised
            data = pd.read_csv(path)
            features = make_features(data)
            x, y = make_supervised(data)
            if x.empty or features.empty:
                raise ValueError("Insufficient complete feature/target history")
            paths = [attempt / name for name in ("features.csv", "training_features.csv", "targets.csv")]
            for frame, output in zip((features, x, y), paths):
                frame.to_csv(output, index=True, date_format="%Y-%m-%d")
            return paths, {"features": paths[0].relative_to(self.directory).as_posix(),
                           "training_features": paths[1].relative_to(self.directory).as_posix(),
                           "targets": paths[2].relative_to(self.directory).as_posix(),
                           "feature_order": list(x.columns), "labeled_origins": len(x), "horizon": 7}
        return self._execute("engineer_features", {"processed_files": processed["files"]}, operation)

    def train_candidate(self, *, trainer=None, trees=100):
        if trainer is None:
            raise PhaseOneDisabled("Training requires the internal worker's trusted adapter")
        features = self._upstream("engineer_features")
        processed = self._upstream("validate_preprocess")
        data_path = self._path(processed["summary"]["processed"])

        def operation(attempt):
            with _artifact_environment(attempt):
                directory = Path(trainer(data_path, trees=trees)).resolve()
            paths = [directory / name for name in
                     ("model.joblib", "metadata.json", "metrics.json", "forecast.json", "complete.json")]
            self._files(paths)
            return paths, {"candidate": directory.relative_to(self.directory).as_posix(),
                           "model_version": directory.name,
                           "test_double": trainer is not existing_training_adapter}
        return self._execute("train_candidate", {"feature_files": features["files"],
                             "processed_files": processed["files"], "trees": trees}, operation)

    def inspect_evaluation(self):
        # Read-only access for test-produced candidates; no new gate or promotion.
        candidate = self.details("train_candidate")
        return _read_json(self._path(candidate["summary"]["candidate"]) / "metrics.json")

    def register_candidate(self, artifact_root):
        candidate = self.details("train_candidate")
        candidate_dir = self._path(candidate["summary"]["candidate"])
        artifact_root = Path(artifact_root).resolve()

        def operation(attempt):
            from .candidate_registry import CandidateRejected, publish_candidate
            try:
                publication = publish_candidate(candidate_dir, self.directory, artifact_root)
            except CandidateRejected as exc:
                raise RunConflict("Candidate registration validation failed") from exc
            record = attempt / "registration.json"
            _atomic_json(record, publication)
            return [record], {"publication": publication}

        reference = self._execute(
            "register_candidate",
            {"candidate_files": candidate["files"], "artifact_root": str(artifact_root)},
            operation,
        )
        stored = self.details("register_candidate")
        from .candidate_registry import CandidateRejected, _verify_published
        try:
            current = _verify_published(artifact_root, candidate["summary"]["model_version"])
        except CandidateRejected as exc:
            raise RunConflict("Published candidate failed revalidation") from exc
        if stored["summary"]["publication"] != current:
            raise RunConflict("Published candidate differs from its durable registration record")
        return {**reference, "model_version": current["model_version"]}
