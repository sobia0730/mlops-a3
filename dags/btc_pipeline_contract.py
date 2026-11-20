"""Standard-library-only run identity shared by the DAG and local wrappers."""
import hashlib
import json
from datetime import datetime, timezone

SCHEMA_VERSION = 1
STAGES = ("fetch", "validate_preprocess", "engineer_features", "train_candidate", "inspect_evaluation")


class PhaseOneDisabled(RuntimeError):
    """Direct pipeline callers must not bypass the internal worker."""


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def utc_timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware immutable run timestamp is required")
    return value.astimezone(timezone.utc)


def make_run_context(dag_id, run_id, anchor):
    if not isinstance(dag_id, str) or not dag_id or not isinstance(run_id, str) or not run_id:
        raise ValueError("Nonempty DAG and run identifiers are required")
    cutoff = utc_timestamp(anchor).replace(hour=0, minute=0, second=0, microsecond=0)
    return {"schema_version": SCHEMA_VERSION, "dag_id": dag_id, "run_id": run_id,
            "run_key": fingerprint({"dag_id": dag_id, "run_id": run_id}),
            "cutoff": cutoff.isoformat()}


def validate_run_context(value):
    if not isinstance(value, dict):
        raise ValueError("Run context must be an object")
    if type(value.get("schema_version")) is not int:
        raise ValueError("Invalid context schema")
    expected = make_run_context(value.get("dag_id"), value.get("run_id"), value.get("cutoff"))
    if value != expected:
        raise ValueError("Invalid run context, key, schema, or cutoff")
    return expected
