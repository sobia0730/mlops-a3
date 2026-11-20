"""Lightweight standard-library HTTP clients used by Airflow task callables."""
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from btc_pipeline_contract import STAGES, validate_run_context

WORKER_STAGES = (*STAGES, "register_candidate")
VERSION_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


class WorkerRequestError(RuntimeError):
    """A trusted internal HTTP stage could not complete."""


def _reject_constant(value):
    raise ValueError(f"Nonfinite JSON number: {value}")


def _secret(environment_name, file_environment_name):
    secret_file = os.environ.get(file_environment_name)
    if secret_file:
        return Path(secret_file).read_text(encoding="utf-8").strip()
    return os.environ.get(environment_name, "").strip()


def _url(value):
    parsed = urlparse(value or "")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or \
            parsed.username or parsed.password or parsed.query or parsed.fragment or \
            parsed.path not in ("", "/"):
        raise ValueError("A valid internal service URL is required")
    return value.rstrip("/")


def _post(url, token, payload, timeout):
    if not token:
        raise ValueError("Internal service authentication is not configured")
    request = Request(
        url,
        data=json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(
                response.read().decode("utf-8"),
                parse_constant=_reject_constant,
            )
    except HTTPError as exc:
        raise WorkerRequestError(f"Internal service returned HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise WorkerRequestError(
            f"Internal service request failed ({type(exc).__name__})") from None
    if not isinstance(result, dict):
        raise WorkerRequestError("Internal service returned an invalid response")
    return result


def execute_worker_stage(stage, context):
    if stage not in WORKER_STAGES:
        raise ValueError("Unsupported pipeline stage")
    context = validate_run_context(context)
    url = _url(os.environ.get("BTC_WORKER_URL"))
    token = _secret("BTC_WORKER_TOKEN", "BTC_WORKER_TOKEN_FILE")
    timeout = 1080 if stage == "train_candidate" else 120
    result = _post(f"{url}/internal/v1/stages/{stage}", token, {"context": context}, timeout)
    if result.get("stage") != stage or "result" not in result:
        raise WorkerRequestError("Internal worker response does not match the requested stage")
    return result["result"]


def reload_candidate(version):
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        raise ValueError("Invalid candidate version")
    url = _url(os.environ.get("BTC_RELOAD_URL"))
    token = _secret("BTC_RELOAD_TOKEN", "BTC_RELOAD_TOKEN_FILE")
    result = _post(f"{url}/internal/v1/reload", token, {"model_version": version}, 60)
    if result.get("active_model_version") != version or result.get("ready") is not True:
        raise WorkerRequestError("API did not confirm the requested active version")
    return result
