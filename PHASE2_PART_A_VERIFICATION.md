# Phase 2 — Part A verification

Verified 19 November 2026, Asia/Karachi. This record distinguishes executed checks
from instructions and deferred work. No screenshots are supplied.

## Scope and file changes

Created `app/__init__.py`, `app/app.py`, `app/model_service.py`,
`gunicorn.conf.py`, `tests/test_api.py`, and this record.
Modified `requirements.txt`, `.env.example`, `README.md`, and `screenshots/README.md`.

Compared SHA-256 checksums before and after implementation: all Phase 1 source
files, existing test files, raw/processed data, registration records and model
artifacts in the baseline were unchanged. New tests use isolated synthetic copies
under ignored `.test-runs/`; they do not edit production artifacts.

No training, fetching, or modification of real model artifacts occurred in Part A.
Tests train small synthetic fixtures only. No Docker, Airflow, Kubeflow,
Kubernetes, CI/CD, model reload endpoint or Git operation was implemented.

## Environment and approved installation

Interpreter: `C:\Users\Dell\Desktop\mlops-a3\.venv\Scripts\python.exe`.
Python 3.13.6. After explicit user approval, executed:

```powershell
.\.venv\Scripts\python.exe -m pip install "Flask==3.1.3"
```

Installed inside `.venv`: Flask 3.1.3, Werkzeug 3.1.9, Jinja2 3.1.6,
itsdangerous 2.2.0, click 8.5.1, blinker 1.9.0, MarkupSafe 3.0.4.
No upgrade option was used and existing project dependency pins were preserved.
`pip check` returned **No broken requirements found**.

Gunicorn 27.0.1 is configured in requirements.txt with `sys_platform == "linux"`.
It was not installed or run on Windows. No new package-installation error occurred.

## Executed automated checks

| Command/check | Observed result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | **64 passed in 19.61 seconds** |
| Existing Phase 1 tests within that run | All 15 passed |
| New API tests within that run | All 49 passed |
| `.\.venv\Scripts\python.exe -m pip check` | No broken requirements found |
| `.\.venv\Scripts\python.exe -m compileall -q app tests/test_api.py gunicorn.conf.py` | Passed |
| Phase 1 file checksum comparison | Unchanged |

The tests verify health/metrics/prediction, default and explicit horizon seven,
custom history, input errors, all required HTTP statuses, corrupted/missing
artifacts, saved metric values, consistent model versions, startup-only loading,
and no training or fetching during inference. Test eligibility records are
synthetic fixtures and do not claim real-world promotion performance.

## Executed local HTTP verification with the real saved model

Started the Flask development server from the project root:

```powershell
.\.venv\Scripts\python.exe -m flask --app "app.app:create_app()" run --host 127.0.0.1 --port 5000 --no-reload
```

Debug mode was off. Selection was `latest_complete_eligible`. Model version was
`20261118T202426Z-9d0c0ad7` for all successful endpoints.

| Request | Observed result |
|---|---|
| GET /health | HTTP 200; status ok, ready true, uptime_seconds, expected version |
| POST /predict with `{}` | HTTP 200; exactly seven positive USD closing-price predictions |
| GET /metrics | HTTP 200; actual validation and held-out test metrics separately labeled |
| POST /predict with `{"forecast_days":3}` | HTTP 400; invalid_request, safe message, request ID |

Forecast origin was 2026-11-17, with dates 2026-11-18 through 2026-11-24. The
saved history was reused: these dates do not imply fetching newer candles or
seven days starting from the current local date.

Latest validation origin: 2026-11-03. Held-out test origin: 2026-11-10.
Values below were read from saved metrics and observed in the API response:

| Metric | Latest validation | Held-out test |
|---|---:|---:|
| MAE (USD) | 909.8764203457353 | 4444.290272544119 |
| RMSE (USD) | 1301.1281669315445 | 4962.4681381155915 |
| MAPE (percent) | 1.1758170668846155 | 6.75906125162245 |

The metrics describe earlier evaluation fits. The saved serving model was refit
on all labeled history; these are not performance claims for future forecasts.
The temporary local server was stopped after verification.

## Reproduce and capture evidence

Start the server with the main README command. In a second PowerShell terminal:

```powershell
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/health
'{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/metrics
'{"forecast_days":3}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
.\.venv\Scripts\python.exe -m pytest -q tests/test_api.py
.\.venv\Scripts\python.exe -m pytest -q
```

These four HTTP commands were executed during verification. The API-only pytest
command is provided for screenshots; the executed automated run was the complete
suite containing those same API tests.

See `screenshots/README.md` for each screenshot's assignment section, Word report
heading, exact PowerShell command, expected result and figure caption. Capture
actual output manually; no images were generated or fabricated.

## Deferred checks and integration limitations

- Gunicorn startup and Linux/container behavior remain unexecuted. Future command:
  `python -m gunicorn --config gunicorn.conf.py 'app.app:create_app()'`.
- Docker runtime evidence, memory under deployment limits and multi-replica behavior
  await later phases.
- Missing/invalid startup artifacts produce 503 until restart. Reload is not
  implemented; no registration changes are adopted automatically by a running API.
- `/health` expresses model readiness. If Kubernetes also uses it for liveness,
  missing shared artifacts may cause restart loops; coordinate probes with Member 2.
- Future Airflow reload must validate a complete eligible model/history/metrics
  bundle before an atomic swap and retain the old bundle on failure. Updating all
  workers/replicas requires coordination beyond one load-balanced HTTP request.
- Default history is static and trusted joblib files are required. API responses
  retain origin dates, and arbitrary custom-history forecasts do not create new
  evaluation metrics.

Stopped after Part A. Phase 3 requires explicit approval.
