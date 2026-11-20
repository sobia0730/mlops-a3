"""Standard-library, fail-closed human approval check; no import-time I/O."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from btc_pipeline_contract import validate_run_context, utc_timestamp


class ApprovalDenied(ValueError):
    """No valid external approval authorizes this exact run and candidate."""


def verify_activation_approval(registration, context, *, approval_root=None,
                               artifact_root=None, now=None):
    try:
        context = validate_run_context(context)
        version = registration["model_version"]
        if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", version):
            raise ValueError("Invalid version")
        if registration["run_key"] != context["run_key"]:
            raise ValueError("Registration run mismatch")
        approvals = Path(approval_root or os.environ.get(
            "BTC_ACTIVATION_APPROVAL_DIR", "/run/btc-approvals")).resolve()
        artifacts = Path(artifact_root or os.environ.get("ARTIFACT_ROOT", "/app/models")).resolve()
        # Pipeline roles must have no write access to the external approval mount.
        if not approvals.is_dir() or os.access(approvals, os.W_OK) or approvals.is_relative_to(artifacts):
            raise ValueError("Approval directory is not independently read-only")
        path = approvals / (context["run_key"] + ".json")
        if path.is_symlink() or path.stat().st_size > 8192:
            raise ValueError("Invalid approval file")

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate approval key")
                result[key] = value
            return result

        approval = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        fields = {"schema_version", "dag_id", "run_id", "run_key", "model_version",
                  "model_sha256", "issued_at", "expires_at"}
        if set(approval) != fields or type(approval["schema_version"]) is not int or \
                approval["schema_version"] != 1:
            raise ValueError("Invalid approval schema")
        if any(approval[key] != expected for key, expected in (
                ("dag_id", context["dag_id"]), ("run_id", context["run_id"]),
                ("run_key", context["run_key"]), ("model_version", version))):
            raise ValueError("Approval candidate/run mismatch")
        issued = utc_timestamp(approval["issued_at"])
        expires = utc_timestamp(approval["expires_at"])
        current = utc_timestamp(now or datetime.now(timezone.utc))
        if not issued <= current < expires or not timedelta(0) < expires - issued <= timedelta(hours=24):
            raise ValueError("Approval expired or not yet valid")
        directory = (artifacts / "registry" / version).resolve()
        if not directory.is_relative_to(artifacts):
            raise ValueError("Artifact escapes registry")
        checksum = approval["model_sha256"]
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError("Invalid approved checksum")
        completion = json.loads((directory / "complete.json").read_text(encoding="utf-8"))
        model = directory / "model.joblib"
        if model.is_symlink():
            raise ValueError("Invalid model file")
        with model.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if completion["model_version"] != version or completion["model_sha256"] != checksum or actual != checksum:
            raise ValueError("Approved checksum mismatch")
        return version
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ApprovalDenied("Exact-candidate activation approval is missing or invalid") from exc
