# Phase 1 evidence checklist

Run from the repository root after dependencies are approved and available.
Use Windows Snipping Tool (Win+Shift+S) to capture actual successful command output.
Save screenshots here using the names below. Do not capture synthetic results as
real BTC results. A failed command is not success evidence; fix it and rerun.
Keep the same PowerShell session so path variables remain available.

1. **01-fetch-success.png** — run:
   ```powershell
   $env:ARTIFACT_ROOT = Join-Path $PWD 'models'
   $raw = python -m src.etl_fetch --start 2015-01-01
   if ($LASTEXITCODE -ne 0) { throw 'Fetch failed' }
   $raw
   Get-Content (Join-Path (Split-Path $raw) 'metadata.json')
   ```
   Capture the returned raw path, provider, retrieval time and row count.
2. **02-dataset-preview.png** — run:
   ```powershell
   $processed = python -m src.preprocess --raw $raw
   if ($LASTEXITCODE -ne 0) { throw 'Preprocessing failed' }
   $processed
   Import-Csv $processed | Select-Object -Last 7 | Format-Table
   ```
   Capture dated OHLCV rows; the latest candle must precede today in UTC.
3. **03-feature-engineering.png** — run:
   ```powershell
   python -m src.features --data $processed
   ```
   Capture eligible origins, features, and seven target columns; widen the terminal.
4. **04-model-training.png** — run:
   ```powershell
   $modelDirectory = python -m src.train_forecast --data $processed
   if ($LASTEXITCODE -ne 0) { throw 'Training failed' }
   $modelDirectory
   Get-Content (Join-Path $modelDirectory 'metadata.json')
   ```
   Capture version, model parameters and training dates. Failed promotion is a valid
   observed outcome, not evidence that the baseline was beaten.
5. **05-evaluation-metrics.png** — run:
   ```powershell
   Get-Content (Join-Path $modelDirectory 'metrics.json')
   ```
   Capture test dates, MAE/RMSE/MAPE, persistence comparison and promotion result;
   use additional screenshots if needed for validation windows.
6. **06-seven-day-forecast.png** — run:
   ```powershell
   $version = Split-Path $modelDirectory -Leaf
   python -m src.predict --version $version --data $processed
   ```
   Capture model version, origin and all seven dated USD predictions.
7. **07-pytest-success.png** — run:
   ```powershell
   python -m pytest -q
   ```
   Capture the actual summary and command. These tests use synthetic fixtures and
   mocked downloads; they do not establish live-source reliability or accuracy.

No screenshots or successful live results are supplied by this checklist.
Actual executed run results and commands to inspect its saved artifacts are in
`../PHASE1_VERIFICATION.md`. Screenshots still need to be captured from real output.

# Part A — Flask API evidence

Use the start command in the main README in one PowerShell terminal. Run the
following commands in another. Capture actual output with Win+Shift+S and paste
the images manually into the Word report. These are instructions, not images.
For a readable JSON body you may also run the matching Invoke-RestMethod request
and pipe to ConvertTo-Json -Depth 10, but retain HTTP-status evidence from curl.

## A1 — Health endpoint

- Suggested filename: **A1-01-health.png**
- Word report heading: **A1 — Health Endpoint and Model Readiness**
- Command:
  ```powershell
  curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/health
  ```
- Expected: HTTP 200, status ok, uptime_seconds, ready true, loaded model_version.
- Figure caption: **Health endpoint reports readiness, uptime and the loaded forecasting model version.**

## A1 — Seven-day prediction endpoint

- Suggested filename: **A1-02-predict.png**
- Word report heading: **A1 — Seven-Day Bitcoin Prediction Endpoint**
- Command:
  ```powershell
  '{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
  Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/predict -ContentType 'application/json' -Body '{}' | ConvertTo-Json -Depth 10
  ```
- Expected: HTTP 200, model version and origin, USD currency, exactly seven consecutive dated positive predictions. Use multiple captures if needed.
- Figure caption: **The prediction endpoint reuses the saved model to return seven consecutive daily BTC closing-price forecasts in USD.**

## A1 — Saved evaluation metrics

- Suggested filename: **A1-03-metrics.png**
- Word report heading: **A1 — Registered Model Evaluation Metrics**
- Command:
  ```powershell
  curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/metrics
  Invoke-RestMethod -Uri http://127.0.0.1:5000/metrics | ConvertTo-Json -Depth 10
  ```
- Expected: HTTP 200, same model version as prediction, latest_validation and held_out_test separately labeled, actual saved MAE/RMSE/MAPE and units. Use multiple captures for long output.
- Figure caption: **The metrics endpoint distinguishes saved validation and held-out test performance for the serving model.**

## A2 — Invalid forecast horizon

- Suggested filename: **A2-01-invalid-horizon.png**
- Word report heading: **A2 — Input Validation and Safe Error Responses**
- Command:
  ```powershell
  '{"forecast_days":3}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5000/predict
  ```
- Expected: HTTP 400, error code invalid_request, safe message that forecast_days must be integer 7, request ID, no traceback or filesystem paths.
- Figure caption: **An unsupported forecast horizon is rejected with HTTP 400 and a structured JSON error.**

## A3 — API and regression tests

- Suggested filenames: **A3-01-api-tests.png**, **A3-02-all-tests.png**
- Word report heading: **A3 — Flask API Unit Tests and Phase 1 Regression Tests**
- Commands:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q tests/test_api.py
  .\.venv\Scripts\python.exe -m pytest -q
  ```
- Expected: actual passing summaries; capture the observed counts, not a prewritten result. Synthetic API fixtures are not live-market accuracy evidence.
- Figure caption: **Flask test-client tests verify endpoint contracts and failure handling, while the complete suite preserves Phase 1 behavior.**

## A3 — Production Gunicorn evidence deferred

- Suggested filename, for later: **A3-03-gunicorn-linux.png**
- Word report heading: **A3 — Production WSGI Server in Linux**
- Later PowerShell inspection command, after the Docker phase creates a container named btc-api:
  ```powershell
  docker logs --tail 50 btc-api
  ```
- Expected later: actual Gunicorn startup, listening address and worker startup logs. The intended Linux startup command is `python -m gunicorn --config gunicorn.conf.py 'app.app:create_app()'`.
- Figure caption, only once verified: **Gunicorn starts the Flask forecasting API inside the Linux container.**
- Status: **Not executed in Part A. No container exists as part of this phase and no Gunicorn runtime screenshot is claimed.**

# Part B Stage 1 — actual Docker evidence

Stage 1 has passed. The real-model API is available at localhost:5001 in
`btc-api-stage1-5001`; internal port is 5000. Existing port-5000 service was left
untouched. Capture actual output manually. No images are generated by these notes.

| Filename | Assignment subsection | Word report heading | PowerShell command | Expected output | Figure caption |
|---|---|---|---|---|---|
| B1-01-build.png | B1 | Multi-stage Docker Image Build | `docker build --progress=plain -f app/Dockerfile -t btc-api:phase3-local .` | Successful builder/runtime stages; repeat builds may use cache | The API image builds using separate dependency builder and non-root runtime stages. |
| B1-02-image-size.png | B1 | Docker Image Size | `docker image ls btc-api` | Local image tag and measured size | Docker lists the built API image and its actual local storage size. |
| B1-03-gunicorn.png | B1 and A3 | Production Gunicorn Startup in Linux | `docker logs --tail 30 btc-api-stage1-5001` | Gunicorn 27.0.1 listening on 0.0.0.0:5000, gthread worker | Gunicorn serves the Flask application inside a Linux container. |
| B1-04-non-root.png | B1 | Non-root Container Identity | `docker exec btc-api-stage1-5001 id` | UID/GID 10001 | The forecasting API runs with a non-root runtime identity. |
| B1-05-health.png | B1 | Container Health and Real Model Loading | `curl.exe --noproxy "*" -sS -i http://127.0.0.1:5001/health` | HTTP 200, ready true, saved model version | The container reports readiness after loading the existing saved forecasting model. |
| B1-06-metrics.png | B1 | Saved Evaluation Metrics in Docker | `curl.exe --noproxy "*" -sS -i http://127.0.0.1:5001/metrics` | HTTP 200, saved validation/test metrics and version | Docker serving retains the saved validation and held-out test metrics. |
| B1-07-memory.png | B1 | Container Resource Usage | `docker stats --no-stream btc-api-stage1-5001` | Measured CPU and memory; values vary over time | Docker reports observed API resource usage under its configured memory limit. |

For **B1-08-prediction.png**, subsection **B1**, report heading **Real Bitcoin
Forecasting Model in Linux**, run:

```powershell
'{}' | curl.exe --noproxy "*" -sS -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:5001/predict
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5001/predict -ContentType 'application/json' -Body '{}' | ConvertTo-Json -Depth 10
```

Expected: HTTP 200, actual model version/origin and seven consecutive dated USD
predictions. Caption: **The containerized API reuses the existing model to return
seven daily closing-price forecasts.** Use multiple images if needed for readability.

For **B1-09-tests.png**, subsection **B1 / regression verification**, report heading
**Phase 1 and API Regression Tests**, run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: passing suite (executed Stage 1 run: 64 passed). Caption: **The complete
regression suite passes after adding Docker packaging.**

## B2/B3/B4 — deferred evidence, not yet executable

Docker currently has about 3.76 GiB RAM. Work stopped at the resource preflight
gate before Compose implementation. The following commands/UI locations are
future evidence plans only: no Compose services, Airflow UI or workflow exists
from this stage. Do not use these rows to claim completed checks.

| Filename | Assignment subsection | Word report heading | Future command or UI location | Expected after later verification | Figure caption, only after success |
|---|---|---|---|---|---|
| B2-01-compose.png | B2 | Compose Service Health | `docker compose --profile airflow ps -a` | API/PostgreSQL/Airflow healthy; init exited 0 | Compose runs the API and Airflow services with a healthy metadata database. |
| B2-02-api.png | B2 | API Through Compose | `curl.exe --noproxy "*" -sS -i http://127.0.0.1:5000/health` | HTTP 200 from the future Compose API, after resolving the occupied host port | The Compose API loads the mounted forecasting model successfully. |
| B2-03-postgres.png | B2 | PostgreSQL Metadata Health | `docker compose exec postgres pg_isready -U airflow -d airflow` | Accepting connections | PostgreSQL is ready to store Airflow metadata. |
| B2-04-airflow-ui.png | B2 | Airflow Web Interface | Browser `http://localhost:8080`, after login | Authenticated UI without exposed credentials; no project DAG yet | Airflow's web interface is accessible from the local Compose stack. |
| B3-01-ci.png | B3 | GitHub Actions CI | Repository → Actions → successful verification job | Lint, tests, Docker build and smoke checks pass | GitHub Actions validates and builds the forecasting service. |
| B4-01-publish.png | B4 | GHCR Publication | Successful publishing job and repository Packages page | Published SHA/latest tags and digest | The verified main-branch image is published to GHCR. |

B3/B4 require later GitHub integration and explicit publishing authorization.
Do not include credentials in screenshots. No GitHub or registry action was performed.

# Latest Stage 2 — low-memory attempt, incomplete

This section supersedes the earlier B2 planning rows. Compose is implemented and
PostgreSQL was verified healthy, but the Airflow download/initialization attempt
was cancelled when Windows free physical memory fell to about 268 MiB. PostgreSQL
was stopped cleanly and its volume retained. The original API remains on port 5001.
No Airflow UI/scheduler/DAG-processor screenshot can honestly be supplied yet.

## Evidence available now

| Filename | Assignment subsection | Word report heading | Exact PowerShell command | Expected current output | Figure caption |
|---|---|---|---|---|---|
| B2-01-compose-validation.png | B2 | Lightweight Compose Configuration | `docker compose --env-file .env.compose --profile airflow config --quiet` followed on the next line by `Write-Output "Validation exit code: $LASTEXITCODE"` | Exit code 0; no configuration dump or secrets | The lightweight Compose configuration validates successfully. |
| B2-02-safe-stop.png | B2 | Resource-limited Rollout Status | `docker compose --env-file .env.compose --profile airflow ps -a` | PostgreSQL exited 0; no claim that Airflow is running | PostgreSQL was stopped cleanly when the staged rollout encountered host-memory pressure. |
| B2-03-postgres-log.png | B2 | PostgreSQL Initialization and Shutdown | `docker compose --env-file .env.compose logs --tail 40 postgres` | Retained database startup/readiness and clean shutdown log entries | PostgreSQL initialized successfully and was shut down without deleting its persistent storage. |
| B2-04-resource-check.png | B2 | Host and Docker Memory Assessment | `docker stats --no-stream` and `Get-CimInstance Win32_OperatingSystem \| Select-Object FreePhysicalMemory,TotalVisibleMemorySize` | Actual current memory values; do not label them as the earlier minimum | Memory measurements guide safe rollout on the 8 GB laptop. |
| B2-05-existing-api.png | B2 / preservation evidence | Existing Forecast API Preserved | `curl.exe --noproxy "*" -sS -i http://127.0.0.1:5001/health` | HTTP 200; existing model ready | The existing Stage 1 API remains available during the resource-limited Compose attempt. |

For immutable stop-state evidence, also use:

```powershell
docker inspect mlops-a3-stage2-postgres-1 --format 'ExitCode={{.State.ExitCode}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}}'
docker volume ls --filter label=com.docker.compose.project=mlops-a3-stage2
```

Caption: **The database exited normally with its data volume retained and no OOM
kill or restart loop.** Do not remove the volume or expose private credential files.

## Evidence deferred until a safe continuation

Do not start these services merely to obtain screenshots while host memory is low.
Use the README's staged startup only after the resource condition is resolved.

| Filename | Assignment subsection | Word report heading | Command/UI after successful startup | Expected later result | Figure caption, only after verification |
|---|---|---|---|---|---|
| B2-06-postgres-health.png | B2 | PostgreSQL Health | `docker compose --env-file .env.compose exec -T postgres pg_isready -U airflow -d airflow` | Accepting connections | PostgreSQL is healthy before Airflow initialization. |
| B2-07-init.png | B2 | Airflow Metadata Initialization | `docker compose --env-file .env.compose --profile airflow ps -a` | Initializer exited 0, migration actually completed | Airflow metadata migrations complete successfully before runtime startup. |
| B2-08-services.png | B2 | Airflow Service Health | `docker compose --env-file .env.compose --profile airflow ps -a` | API server, DAG processor and scheduler healthy simultaneously | All required Airflow runtime services are healthy together. |
| B2-09-monitor.png | B2 | Scheduler and DAG Processor Heartbeats | `curl.exe --noproxy "*" -sS http://127.0.0.1:8080/api/v2/monitor/health` | Healthy database/scheduler/DAG-processor status | Airflow reports healthy metadata, scheduler and DAG processor heartbeats. |
| B2-10-ui.png | B2 | Airflow Web Interface | Browser http://localhost:8080 after private login | Authenticated UI; empty DAG list expected | The local Airflow web interface is available without creating project DAGs. |
| B2-11-compose-api.png | B2 | Optional Compose-managed Forecast API | `curl.exe --noproxy "*" -sS -i http://127.0.0.1:5002/health` | HTTP 200 from a separately verified optional API | The Compose-managed API loads the read-only model artifacts without replacing the existing API. |

The complete pytest suite was not rerun during this low-memory attempt. Any future
pytest screenshot must show a newly executed result, not relabel the Stage 1 run.
Stage 3 workflow/registry evidence remains unimplemented and unexecuted.

# Targeted Airflow API startup fix — 20 November 2026

The password-file error is fixed and the API server is healthy at localhost:8080.
Scheduler/DAG processor/triggerer were intentionally not started; do not label
the entire stack healthy. Earlier stopped-state screenshots describe prior runs.
Never capture credential files, passwords, login request bodies or access tokens.

| Filename | Assignment subsection | Word report heading | Exact command or UI location | Expected result | Figure caption |
|---|---|---|---|---|---|
| B2-auth-01-validation.png | B2 | Authentication Storage Configuration | `docker compose --env-file .env.compose --profile airflow config --quiet` followed by `Write-Output "Validation exit code: $LASTEXITCODE"` on a new line | Exit code 0 | Compose validates with dedicated persistent writable authentication storage. |
| B2-auth-02-service-health.png | B2 | Airflow API Server Startup | `docker compose --env-file .env.compose --profile airflow ps -a` | API server and PostgreSQL healthy; initializer exited 0 | The Airflow API server starts successfully after the password-storage fix. |
| B2-auth-03-mount-protection.png | B2 | Writable Authentication State and Protected Secrets | `docker inspect mlops-a3-stage2-airflow-api-server-1 --format '{{range .Mounts}}{{.Destination}} RW={{.RW}}{{println}}{{end}}'` | Auth directory RW=true; original secrets/models/DAGs RW=false | Only the persistent authentication directory is writable; original secrets and models remain read-only. |
| B2-auth-04-ui.png | B2 | Airflow Web Interface | Browser http://localhost:8080; sign in privately as student | UI available with existing credentials | The Airflow web interface is available using the preserved account credentials. |
| B2-auth-05-resource-usage.png | B2 | API Server Resource Usage | `docker stats --no-stream` | Actual current memory; caps unchanged | The repaired API server operates within its existing memory cap. |

For **B2-auth-06-http-health.png**, report heading **Airflow HTTP Availability**, run:

```powershell
(Invoke-WebRequest -UseBasicParsing -Uri http://127.0.0.1:8080/).StatusCode
curl.exe --noproxy "*" -sS -i http://127.0.0.1:8080/api/v2/monitor/health
```

Expected: HTTP 200 for the UI and monitor; metadatabase healthy. Scheduler,
DAG-processor and triggerer statuses may be unhealthy because those services were
not started in this targeted fix. Caption: **The Airflow web endpoint responds
successfully while the monitor distinguishes database health from inactive services.**

# Latest Stage 2 continuation — all required Airflow runtime services verified

On 20 November the DAG processor was started and verified first, then the scheduler.
PostgreSQL, API server, DAG processor and scheduler are now healthy together. This
supersedes earlier screenshots/notes describing those components as unstarted.
No BTC DAGs were created and the original forecasting API remains stopped.

Capture actual current output manually; do not capture passwords or private files.

| Filename | Assignment subsection | Word report heading | Exact PowerShell command/UI location | Expected output | Figure caption |
|---|---|---|---|---|---|
| B2-runtime-01-services.png | B2 | Simultaneous Airflow Services | `docker compose --env-file .env.compose --profile airflow ps -a` | PostgreSQL/API server/processor/scheduler healthy; init exited 0 | All required Airflow runtime services operate simultaneously with the metadata database. |
| B2-runtime-02-postgres.png | B2 | Metadata Database Readiness | `docker compose --env-file .env.compose exec -T postgres pg_isready -U airflow -d airflow` | Accepting connections | PostgreSQL remains ready while both Airflow background services run. |
| B2-runtime-03-heartbeats.png | B2 | Scheduler and DAG Processor Health | `curl.exe --noproxy "*" -sS http://127.0.0.1:8080/api/v2/monitor/health` | metadatabase, scheduler and dag_processor healthy, heartbeat timestamps | The Airflow monitor confirms healthy scheduler and DAG-processor heartbeats. |
| B2-runtime-04-memory.png | B2 | Low-memory Runtime Verification | `docker stats --no-stream` | Actual current usage within the existing caps; values vary | The lightweight Airflow stack operates within its configured memory caps during idle verification. |
| B2-runtime-05-ui.png | B2 | Airflow UI with Background Services Running | Browser http://localhost:8080, sign in privately | Accessible interface, no project DAGs expected | The Airflow UI remains accessible while scheduler and DAG processor are running. |

The monitor also reports the triggerer down/unhealthy because it is intentionally
not configured. Explain that field in the report; do not start another service
merely to change its status. This configuration has no deferrable tasks.

For **B2-runtime-06-processor-logs.png**, report heading **DAG Processor Startup**:

```powershell
docker compose --env-file .env.compose logs --tail 50 airflow-dag-processor 2>&1 | Where-Object { $_ -notmatch '(?i)password|secret|token|credential|authorization|://.*@' }
```

Expected: bundle discovery and zero project DAG files, with no error traceback.
The `# Errors` table heading is not an error entry. Caption: **The DAG processor
loads the configured empty DAG bundle without introducing a BTC workflow.**

For **B2-runtime-07-scheduler-logs.png**, report heading **LocalExecutor Scheduler Startup**:

```powershell
docker compose --env-file .env.compose logs --tail 60 airflow-scheduler 2>&1 | Where-Object { $_ -notmatch '(?i)password|secret|token|credential|authorization|://.*@' }
```

Expected: LocalExecutor loaded, scheduler startup and local worker startup.
Caption: **The scheduler starts with LocalExecutor and the existing single-task parallelism setting.**

For **B2-runtime-08-no-oom.png**, report heading **Container Stability Checks**:

```powershell
$taskIds = @(docker compose --env-file .env.compose --profile airflow ps -q)
foreach ($taskId in $taskIds) {
    docker inspect $taskId --format '{{.Name}} OOMKilled={{.State.OOMKilled}} Restarts={{.RestartCount}} Health={{if .State.Health}}{{.State.Health.Status}}{{end}}'
}
```

Expected: OOMKilled=false, Restarts=0, Health=healthy for the four running services.
Caption: **The verified services remain healthy without OOM kills or restart loops.**

These are idle infrastructure checks, not BTC pipeline execution, training-load,
or optional Compose-managed forecasting API evidence. Stage 3 is not implemented.
