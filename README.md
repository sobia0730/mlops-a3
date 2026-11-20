# BTC-USD forecasting — Phase 1 and Part A API

Member 1's reusable ingestion, preprocessing, evaluation and seven-day model.
The full assignment was reviewed. Its named algorithms are examples; this phase
uses the explicitly approved CPU Random Forest. Required script names are retained.
Part A adds a read-only Flask inference API. Part B Stage 1 adds a verified
Docker image. Lightweight Stage 2 Compose configuration is now implemented;
observed runtime results are recorded separately in PHASE3_PART_B_VERIFICATION.md.
CI/CD, Kubernetes, Kubeflow and Git setup remain outside the implemented scope.

## Environment and dependencies

Detected Python: 3.13.6. Runtime dependencies are in requirements.txt; pytest is in
requirements-dev.txt. Direct Windows versions match the verified local environment;
the Linux-only Gunicorn pin has not yet been runtime-tested.
transitive dependencies are not a complete lockfile.
No package installation is implied by running source inspection.

After approving installation, an isolated environment is recommended:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Use that interpreter instead of `python` in the following commands if using a venv.
Activation is optional, avoiding PowerShell execution-policy changes.

## Run in PowerShell

Run from the repository root. Each successful command prints its output path.
Check `$LASTEXITCODE` before proceeding; do not continue on a failed command.
All runs create unique snapshots/versions and never overwrite existing datasets.

```powershell
$env:ARTIFACT_ROOT = Join-Path $PWD 'models'
$raw = python -m src.etl_fetch --start 2015-01-01
if ($LASTEXITCODE -ne 0) { throw 'Fetch failed' }
$raw
$processed = python -m src.preprocess --raw $raw
if ($LASTEXITCODE -ne 0) { throw 'Preprocessing failed' }
$processed
python -m src.features --data $processed
if ($LASTEXITCODE -ne 0) { throw 'Features failed' }
$modelDirectory = python -m src.train_forecast --data $processed
if ($LASTEXITCODE -ne 0) { throw 'Training failed' }
$modelDirectory
$version = Split-Path $modelDirectory -Leaf
Get-Content (Join-Path $modelDirectory 'metrics.json')
python -m src.predict --version $version --data $processed
python -m pytest -q
```

`--output <new-path.json>` optionally saves a prediction; existing files are rejected.
Use `python -m pip freeze` to capture exact versions once installation is approved
and verification succeeds. Artifact metadata records core fitted-package versions.

## Data and forecasting design

yfinance retrieves unadjusted daily BTC-USD OHLCV with today's UTC date as an
exclusive end. Any current-day candles are removed. Cryptocurrency daily dates
are interpreted as UTC boundaries. Provider errors and invalid/stale data trigger
up to three attempts with exponential backoff; terminal errors exit nonzero.
There is no silent cached fallback. Previous snapshots remain untouched.

Validation rejects null/nonfinite observations, duplicate dates, missing calendar
days, nonpositive prices, negative volume, and inconsistent OHLC ranges. Rows are
sorted, but invalid prices are never imputed. Raw snapshots preserve downloaded
columns after incomplete-candle removal; processed CSVs contain canonical OHLCV.

Features include current close (available after the completed origin candle),
lags 1/2/3/7/14/30, daily return, trailing 7/30-day averages, trailing 7/30-day
return volatility, volume and relative daily range. No centered windows, backward
fill or fitted scaling. Warm-up rows are excluded. Targets are closes at t+1..t+7.

A bounded RandomForestRegressor predicts all seven targets directly: 100 trees,
depth 10, minimum leaf size 2, fixed seed 42 and two CPU workers. No GPU required.
The model cannot extrapolate well outside historical price ranges; beating the
persistence baseline is not guaranteed.

The last seven observations form a single untouched seven-day test window.
Three preceding nonoverlapping seven-day validation windows use expanding
training history. Each fit admits only origins whose seventh target is at or
before its forecast origin. Test labels never enter its training fit. Earlier
validation outcomes may become training history for later chronological fits.
Parameters are fixed before evaluation; the test does not select parameters.

MAE/RMSE are USD, MAPE is percent, computed across each seven-day window.
Stored actuals, predictions and target dates support horizon-level inspection.
Persistence repeats the close at the forecast origin. Promotion eligibility uses
mean validation MAE <= configured ratio times mean persistence validation MAE.
Test metrics are reporting evidence only. A zero-error baseline requires zero
model MAE. Failed candidates remain saved but receive no registration record.

The final artifact is refit on all labeled history; its holdout metrics describe
the earlier evaluation fits, not an evaluation of that refit on unseen data.
Forecast dates start after the last observed daily candle, including weekends.

## Shared contracts for Member 2

| Item | Contract |
|---|---|
| Persistence root | `ARTIFACT_ROOT`, default `models`; later mount `/app/models` |
| Raw | `data/raw/<snapshot_id>/btc_usd_daily.csv` plus source metadata |
| Processed | `data/processed/<snapshot_id>/btc_usd_daily.csv` plus provenance hash |
| CSV schema | `date,open,high,low,close,volume`; dates YYYY-MM-DD; USD prices |
| Model | `registry/<version>/model.joblib`, `metadata.json`, `metrics.json`, `forecast.json`, `complete.json` |
| Registration | `registrations/<version>.json` only for validation-gate passes |
| Forecast JSON | model_version, currency USD, forecast_origin_date, generated_at, predictions |
| Prediction records | Exactly seven `{date, predicted_close}` objects, ordered calendar dates |

Load only trusted local joblib files; pickle-based artifacts can execute code.
Load only complete versions, using the same compatible Python/package environment.
Metadata records feature order, parameters, training dates, source hash and versions.

Reusable functions: `etl_fetch.fetch_data`, `preprocess.preprocess`,
`features.make_features/make_supervised`, `train_forecast.train`,
`predict.load_artifact/forecast`. Functions return paths/data or raise errors;
module entry points return nonzero on failures. Imports perform no network calls.

Environment variables: `ARTIFACT_ROOT`, `BTC_SYMBOL` (BTC-USD only),
`BTC_START_DATE` (2015-01-01), `MAX_DATA_AGE_DAYS` (2),
`PROMOTION_MAX_MAE_RATIO` (1.0). `.env.example` documents values; it is not auto-loaded.
`MODEL_STAGE` is reserved for later deployment and is not used by Phase 1.

The earlier plan's mutable `production.json` pointer is deferred to avoid
overwriting files. Consumers explicitly select an eligible version and verify
`complete.json`; registration alone does not activate a version. A future
single-writer promotion process must coordinate atomic model selection and
reload across replicas. PVC access mode and Airflow/KFP scheduling ownership
remain Member 2 integration decisions.

Part A implements GET /health, POST /predict and GET /metrics, described below.
Reload notification remains a later internal API concern.

## Verification status

Tests use synthetic OHLCV and mocked providers, not real-market accuracy claims.
The executed live run and final 15 passing tests are recorded in
`PHASE1_VERIFICATION.md`, including the unrelated global pip-check conflict.
See `screenshots/README.md` for honest capture instructions. Live data fetching,
real model evaluation and test execution must be reported separately; source code
or a successful compile does not prove a successful live run.

## Part A: run the Flask API on Windows

Use the existing `.venv`. Flask 3.1.3 was installed after explicit approval.
Run from the repository root in PowerShell:

```powershell
$env:ARTIFACT_ROOT = Join-Path $PWD 'models'
$env:FORECAST_DATA_PATH = 'data/processed/20261118T202249Z-2c17cd65/btc_usd_daily.csv'
# Optional pin; omit to select the newest complete eligible registration at startup:
# $env:MODEL_VERSION = '20261118T202426Z-9d0c0ad7'
.\.venv\Scripts\python.exe -m flask --app "app.app:create_app()" run --host 127.0.0.1 --port 5000 --no-reload
```

Use a second PowerShell terminal for requests. `curl.exe` avoids PowerShell's
`curl` alias; piping JSON through stdin avoids Windows native-argument quoting
differences. `--noproxy "*"` makes these localhost checks independent of proxies.

```powershell
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/health
'{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/metrics
'{"forecast_days":3}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
.\.venv\Scripts\python.exe -m pytest -q tests/test_api.py
.\.venv\Scripts\python.exe -m pytest -q
```

Stop the development server with Ctrl+C. The Flask development server is for
local verification only; debug and automatic reload are disabled in this command.

## Part A serving contract

`app/app.py:create_app(config=None)` constructs a startup `ModelService`. The
service calls the existing `src.predict.load_artifact` once, validates registration,
completion/model checksum, history hash, saved metrics and a smoke forecast, then
keeps model/metadata/history/metrics together in memory. No network access,
training or per-request model loading occurs unless the optional deployment-state
file changes. A failed startup load without a usable recovery version leaves the
service unready.

Selection defaults to the newest complete registered version, using descending
Phase 1 version identifiers (UTC timestamp then suffix as deterministic tie-break).
Registrations without completion markers are skipped. A selected corrupt version
produces 503 rather than silently falling back. `MODEL_VERSION` pins an eligible
complete version. Later registrations do not change a running process automatically.
When the authenticated Phase 2 reload is configured, an atomic state-file change
is revalidated by each API process before it switches bundles. Metrics always
describe the active serving version.

`FORECAST_DATA_PATH` is relative to `ARTIFACT_ROOT` or an absolute path inside it.
When omitted, the metadata's original path is resolved against the project root.
For relocated/container storage explicitly configure both variables. Default
history must match the saved data hash and model origin. Defaults do not fetch
new candles or impose a new staleness policy: dates remain tied to the saved origin.

| Endpoint | Success contract |
|---|---|
| GET /health | 200 with status `ok`, monotonic-process uptime_seconds, model_version, ready true |
| POST /predict | 200 with unchanged Phase 1 forecast JSON and exactly seven future calendar dates |
| GET /metrics | 200 with model_version, selection_policy, units, latest_validation, all validation windows, held_out_test and evaluation_note |

Prediction accepts an empty body, `{}`, or `{"forecast_days":7}`. It rejects any
other horizon, noninteger values (including booleans), unsupported fields and
query parameters. Nonempty bodies must use a JSON media type. Explicit JSON null,
duplicate object fields, NaN/Infinity constants and malformed JSON are rejected.

Optional `historical_data` is an array of 31–3660 records, each containing exactly
`date,open,high,low,close,volume`. Use ISO YYYY-MM-DD dates and finite numeric JSON
OHLCV values. Dates must cover consecutive completed UTC candles; volume must be
nonnegative and prices positive with consistent OHLC ranges. The final date must
be on or after the model's last observed date. Incompatible numeric magnitudes
are rejected. Unsorted valid rows are sorted by the existing validator.
Custom history is request-local and neither updates saved evaluation nor refits
the model. Filesystem paths and precomputed feature arrays are never accepted.

For example, send a saved processed dataset's final 31 rows without editing it:

```powershell
$rows = @(Import-Csv (Join-Path $env:ARTIFACT_ROOT $env:FORECAST_DATA_PATH) | Select-Object -Last 31 | ForEach-Object {
    @{date=$_.date; open=[double]$_.open; high=[double]$_.high; low=[double]$_.low; close=[double]$_.close; volume=[double]$_.volume}
})
$body = @{forecast_days=7; historical_data=$rows} | ConvertTo-Json -Depth 5 -Compress
$body | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
```

Error statuses: 400 invalid JSON/parameters/history; 413 oversized body; 415
unsupported media type; 404 unknown endpoint; 405 unsupported method; 503 missing
or invalid serving bundle; 500 unexpected internal failure. Errors contain only
`error.code`, a safe `error.message`, and generated `error.request_id`.
Responses include X-Request-ID and Cache-Control: no-store. Application logs use
request ID, registered route, status, elapsed time, version and exception type,
without payloads, query values, artifact paths or exception text. Standard local
development-server access logs still display requested URLs; never put secrets
in URL parameters.

Additional configuration: `MAX_CONTENT_LENGTH` defaults to 1048576 bytes and
`LOG_LEVEL` defaults to INFO. Gunicorn uses `PORT`, default 5000. Flask's local
CLI port is controlled by its explicit `--port` option. Environment files are
documentation only and are not auto-loaded by this application.

## Production WSGI and future orchestration contract

Gunicorn 27.0.1 is a Linux-only requirement. It has not been installed or executed
on Windows. `gunicorn.conf.py` configures one gthread worker, two threads, a
60-second timeout and PORT-based binding. The later Linux/container command is:

```bash
python -m gunicorn --config gunicorn.conf.py 'app.app:create_app()'
```

This is configuration only; Gunicorn runtime evidence is deferred to the Docker
phase. Source: https://pypi.org/project/gunicorn/ . Flask dependency:
https://pypi.org/project/Flask/ . Multiple workers duplicate the loaded model;
measure memory before increasing the worker count under Kubernetes limits.

`/health` is a readiness check: it returns 503 when no usable serving bundle was
loaded. Using it for Kubernetes liveness too can cause repeated restarts when
shared artifacts are missing. Member 2 should coordinate startup/readiness probes
and a liveness strategy that distinguishes a missing model from a dead process.
No Kubernetes configuration is implemented in Part A.

## Part C Phase 2 — implemented, runtime gated

The paused `btc_etl_pipeline` DAG now calls a small allow-listed worker HTTP API.
The worker reuses the existing pipeline and training code, serializes jobs with a
cross-process lock, and runs candidate training in a separate process. Run
manifests and candidate outputs are isolated by run identity. Registration reuses
the existing validation-only promotion gate and rejects incomplete or corrupted
packages without replacing an existing registry version.

The Flask API has an authenticated internal reload/rollback endpoint. It validates
the registered model, checks artifact and data provenance, atomically updates a
shared deployment-state file, and checks that state on requests so each Gunicorn
process follows the same active version. A failed reload leaves the previous
bundle and deployment pointer intact.

This is implementation and synthetic-test coverage only. No Phase 2 container
was built or started, no task was triggered, no live BTC data was fetched, and no
serving model was activated. The DAG remains paused, and
`BTC_PIPELINE_PHASE2_ENABLED` is explicitly `false` in Compose. The independent
`secrets/worker-token` and `secrets/model-reload-token` files are not provisioned;
do not reuse Airflow credentials. Runtime deployment requires those separately
provided secrets and explicit approval to start the worker/API services or enable
the DAG.

The Stage 1 API container and existing model artifacts remain untouched. Existing
Airflow/PostgreSQL resource limits are unchanged; the worker has its own 768 MiB
cap. The new image must be rebuilt before the worker can run because its code and
the shared state-directory permissions are part of the image.

Part A results are in `PHASE2_PART_A_VERIFICATION.md`. Screenshot/report commands
are in `screenshots/README.md`; Phase 2 screenshot commands are supplied with the
verification report.

## Part B Stage 1 — verified Docker API

Build from the project root; the context excludes model/data files and `.venv`:

```powershell
docker build --progress=plain -f app/Dockerfile -t btc-api:phase3-local .
docker image ls btc-api
```

The two stages use Python 3.13.6 slim Bookworm. Runtime dependencies are cached
independently of source, and the final image runs Gunicorn as UID/GID 10001.
The runtime contains CA certificates and libgomp1, but no build toolchain, tests,
secrets, model weights or datasets. Models must be supplied through storage.

Actual Stage 1 verification used localhost:5001 because an existing service was
already using 5000. The internal API port remains 5000. To create a new container
when the name is unused:

```powershell
docker run -d --name btc-api-stage1-5001 --init --memory 512m --cpus 1 --read-only --tmpfs /tmp:rw,nosuid,size=32m --cap-drop ALL --security-opt no-new-privileges:true -p 127.0.0.1:5001:5000 --mount "type=bind,source=C:\Users\Dell\Desktop\mlops-a3\models,target=/app/models,readonly" -e MODEL_VERSION=20261118T202426Z-9d0c0ad7 -e FORECAST_DATA_PATH=data/processed/20261118T202249Z-2c17cd65/btc_usd_daily.csv btc-api:phase3-local
```

The verification container is already created and left running for screenshots;
do not rerun that command with its existing name. Check it with:

```powershell
docker logs --tail 30 btc-api-stage1-5001
docker inspect btc-api-stage1-5001 --format '{{.State.Health.Status}}'
docker exec btc-api-stage1-5001 id
docker exec btc-api-stage1-5001 python --version
docker exec btc-api-stage1-5001 python -m pip check
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5001/health
'{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5001/predict
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5001/metrics
docker stats --no-stream btc-api-stage1-5001
```

Stop reversibly with `docker stop btc-api-stage1-5001`; resume with
`docker start btc-api-stage1-5001`. Do not delete models or Docker volumes.
The unsuccessful initial container `btc-api-stage1` was retained after its port
5000 binding failure; it did not serve traffic or modify models.

Docker health checks call /health every 30 seconds, with a 60-second startup
grace period. An unhealthy model state does not cause Docker to repair artifacts.
Kubernetes will need its own readiness/liveness configuration later.

Stage 1 passed real Linux inference checks and all 64 regression tests. The initial
resource gate was subsequently replaced by the explicitly approved low-memory
Stage 2 plan below. Docker/WSL2 allocation remains unchanged at approximately
3.76 GiB. Full observed results and limitations are in PHASE3_PART_B_VERIFICATION.md.

## Part B Stage 2 — low-memory Compose

**Current status: PostgreSQL, API server, DAG processor and scheduler are verified
healthy simultaneously.** The initial low-memory stop and API password-file error
are historical; the 20 November continuation successfully started the processor,
then scheduler with the existing caps. The UI returned HTTP 200 and the monitor
reported healthy database/scheduler/processor heartbeats. The intentionally absent
triggerer is reported down and is not needed for this empty-DAG configuration.
Final container usage summed to about 656 MiB, with about 2.39 GiB Linux headroom
and 1.11 GiB Windows free memory. These are idle snapshots, not training benchmarks.
The optional Compose forecasting API was not started. The original Stage 1 API
container remains stopped and untouched. See the verification record for current
versus historical measurements. No Docker/WSL2 allocation or resource caps changed;
reassess memory before any further rollout or task execution.

This is a local learning environment. Do not treat a healthy idle stack as proof
that future model training will fit. No DAGs or reload functionality are included.
The original `btc-api-stage1-5001` is not controlled or stopped by this Compose file.
An optional Compose API uses port 5002, avoiding both existing host ports 5000/5001.

Verified image tags and pinned manifest digests are in `.env.compose.example`:
Airflow 3.4.0 on Python 3.12, and PostgreSQL 16 Bookworm. Airflow's environment is
isolated from the model-serving Python 3.13.6 image. Nothing is installed into the
host `.venv` for Airflow.

Prepare local files without printing secret values or replacing existing files:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\prepare-local.ps1
docker compose --env-file .env.compose --profile airflow config --quiet
```

The execution-policy flag affects this process only; it does not change the saved
Windows policy. It is needed on this machine because direct .ps1 execution is
disabled. The helper generates random PostgreSQL/authentication/signing secrets
under ignored `secrets/`, creates `.env.compose` from the nonsecret example, and
creates an empty `dags/`. Existing complete secret sets are retained; a partial set
causes an error without replacement. Protect these plaintext local files. Do not
print them, put them in Git, or include them in screenshots. Local Compose secret
mounts are not a production encrypted-secret store.

Airflow UI username: `student`. Read the corresponding password privately in
`secrets/airflow-passwords.json`. Pre-seeding this file avoids auto-generated
password announcements. Do not delete secrets while retaining the metadata volume,
since that can make retained credentials and encryption keys inconsistent.

Simple Auth Manager writes its password file even when credentials are pre-seeded.
The helper therefore copies the original seed once to
`secrets/airflow-auth/airflow-passwords.json`, preserving an existing runtime copy.
Only the API server mounts that directory writable at `/opt/airflow/auth` and uses
that password-file path. The original seed and database/Fernet/JWT secrets remain
read-only under `/run/secrets`; model and DAG mounts remain read-only. The runtime
copy persists on the host across container recreation and is excluded from Git
and Docker build context. Keep this directory private just like the original
secrets. Do not reseed or replace it on each startup.

Services use LocalExecutor, parallelism 1, one active task/run per DAG, one parsing
process, one API worker, no example DAGs, no Redis/Celery/triggerer, and no automatic
restarts. Memory caps: PostgreSQL 256 MiB, API server 768 MiB, DAG processor 512 MiB,
scheduler 768 MiB, temporary initializer 768 MiB. Swap is capped at the same memory
limit per container; Docker/WSL2 settings are not changed.

PostgreSQL is on an internal network with no published database port. The UI binds
only to 127.0.0.1:8080. Logs and PostgreSQL data persist in project-scoped named
volumes. Empty DAGs and model artifacts are mounted read-only. Initialization
migrates the database and exits; runtime components require completed initialization.

### Gradual startup — check resource headroom after each command

Do not start every service at once. Commands are provided for reproducibility;
check the verification record for which ones actually ran successfully.

```powershell
docker compose --progress quiet --env-file .env.compose --profile airflow up -d --wait --wait-timeout 120 postgres
docker compose --env-file .env.compose exec -T postgres pg_isready -U airflow -d airflow
docker stats --no-stream

docker compose --progress quiet --env-file .env.compose --profile airflow up --no-deps airflow-init
docker compose --env-file .env.compose --profile airflow ps -a
docker stats --no-stream

docker compose --progress quiet --env-file .env.compose --profile airflow up -d --no-deps --wait --wait-timeout 180 airflow-api-server
docker stats --no-stream
docker compose --progress quiet --env-file .env.compose --profile airflow up -d --no-deps --wait --wait-timeout 180 airflow-dag-processor
docker stats --no-stream
docker compose --progress quiet --env-file .env.compose --profile airflow up -d --no-deps --wait --wait-timeout 180 airflow-scheduler
docker compose --env-file .env.compose --profile airflow ps -a
docker stats --no-stream
```

The explicit --no-deps commands assume the preceding startup steps passed. If a
step fails, stop the most recently started service and inspect its failure without
repeated restarts. Do not proceed merely because its container exists. CLI image
downloads can take time before initialization begins.

For memory headroom, the existing Stage 1 API can inspect the Linux VM without
changing it:

```powershell
docker exec btc-api-stage1-5001 python -c "from pathlib import Path; m={r.split(':')[0]:int(r.split()[1]) for r in Path('/proc/meminfo').read_text().splitlines()}; print({k:round(m[k]/1024,1) for k in ('MemTotal','MemAvailable')})"
```

Values are MiB. Aim for at least approximately 700 MiB available and also monitor
Windows responsiveness; container memory totals omit some VM overhead. Check
Windows free physical memory with:

```powershell
Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,TotalVisibleMemorySize
```

Windows values are KiB. Docker service health does not establish that the Windows
desktop has adequate headroom. Stop rollout if the host becomes unresponsive.

### Health, UI and optional API verification

```powershell
curl.exe --noproxy "*" -sS -i http://127.0.0.1:8080/api/v2/monitor/health
docker compose --env-file .env.compose exec -T postgres pg_isready -U airflow -d airflow
docker compose --env-file .env.compose --profile airflow ps -a
```

Open http://localhost:8080 and log in as student using the private local password.
An empty DAG list is expected. API-server HTTP health alone does not establish
scheduler/DAG-processor readiness; inspect all statuses in the monitor JSON and
Compose health. The processor health check reads its heartbeat from the API server
with a small standard-library probe, avoiding a heavy second Airflow CLI process.

Only after all Airflow services are stable and memory permits, the optional API
can be verified on a separate port without stopping the Stage 1 container:

```powershell
docker compose --progress quiet --env-file .env.compose --profile api up -d --wait --wait-timeout 120 api
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5002/health
'{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5002/predict
curl.exe --noproxy "*" -sS -i http://127.0.0.1:5002/metrics
```

This is a temporary parallel verification, not a handoff. A future handoff would
require explicit permission to stop the original container; no such stop occurs
automatically. Do not launch another API if headroom is inadequate.

### Reversible shutdown

```powershell
docker compose --env-file .env.compose stop api
docker compose --env-file .env.compose stop airflow-scheduler
docker compose --env-file .env.compose stop airflow-dag-processor
docker compose --env-file .env.compose stop airflow-api-server
docker compose --env-file .env.compose stop postgres
```

These commands preserve containers, volumes, secrets, models and the original
Stage 1 API. Never use volume deletion or pruning for this workflow. Stage 3 GitHub Actions configuration remains outside scope. Part C Phase 2
runtime integration and activation still require separate approval.
