# MLOps Assignment 3 — Member 1 Final Verification

**Review date:** 2026-11-20  
**Project:** `C:\Users\Dell\Desktop\mlops-a3`

## Executive summary

Part A, Part B1, Part B2, and the Part C DAG/worker integration are present. The Phase 3 safety changes were reviewed without removing or overwriting prior work. The BTC DAG execution gate remains `false`; the scheduler-only approval mount is not applied. No BTC run, training, model activation, or reload was performed in this review.

The serving API is healthy and reports model version `20261118T202426Z-9d0c0ad7`. Its model checksum matches the registry completion record, and the history checksum matches the model metadata. Six current Stage 2 services were healthy at the final check. The Stage 1 container was not operated.

Real isolated training is **not ready for approval yet**: host memory is limited, and the assessment output path must be explicitly selected outside the serving model tree. A controlled DAG run also needs an operational pause between candidate registration and activation so a human can review and approve the exact candidate.

## Existing Phase 3 changes reviewed

The worktree contained 13 prior Phase 3 files: five modified files and eight new files. This report is the only file added by this review.

| State before this report | File |
|---|---|
| Modified | `.dockerignore` |
| Modified | `.gitignore` |
| Modified | `dags/btc_etl_pipeline.py` |
| Modified | `src/worker_service.py` |
| Modified | `tests/test_btc_dag.py` |
| New | `dags/btc_activation_approval.py` |
| New | `docker-compose.approval.yml` |
| New | `docker-compose.assessment.yml` |
| New | `scripts/monitor-assessment.ps1` |
| New | `src/assessment_runner.py` |
| New | `tests/test_activation_approval.py` |
| New | `tests/test_assessment_config.py` |
| New | `tests/test_training_deadline.py` |
| Added by this review | `FINAL_MEMBER1_VERIFICATION.md` |

No staged changes were reported. No tracked or untracked changes were reported under `models`, `data`, `secrets`, or the environment-file paths. Those paths are ignored, so Git status is not an inventory of their contents. No secret values were read. The serving artifact checksum checks below provide an additional integrity comparison.

## Safety implementation review

### Training deadline and process cleanup

`src/worker_service.py` defaults `TRAINING_DEADLINE_SECONDS` to 900 and rejects values outside 1–1000 seconds. Training runs in a spawned child process. The parent joins for the deadline, then on timeout terminates the child, waits up to five seconds, escalates to kill if still alive, and waits again. It reports cleanup failure if the child remains alive. Queue resources are closed without an unbounded feeder-thread join. The tests mock the process lifecycle; no real fitting was run.

### Exact-candidate activation approval

`dags/btc_activation_approval.py` fails closed if approval is missing or malformed, the registration/run key differs, the candidate version differs, the approval is outside its validity interval, the approval lifetime exceeds 24 hours, or the model checksum does not match both the approval and `complete.json`.

The run key is derived from the DAG ID and run ID and is checked against both the registration and approval. The approval record binds the model version and SHA-256 checksum. The DAG calls this verifier before calling the API reload client; there is no approval-writing task or self-approval path.

The optional `docker-compose.approval.yml` adds only a read-only approval-directory mount to the scheduler. The override is **not applied**, the host `approvals` directory is absent, and the live scheduler has no approval-directory environment setting or mount. Missing approval therefore remains a fail-closed condition.

**Operational consideration:** registration is immediately followed by activation. With no approval file, activation fails closed. A human approval process must therefore arrange candidate review after registration and before a deliberate retry/clear of the activation task, or introduce a separately approved explicit waiting gate. Do not assume the current DAG pauses automatically for review.

### Isolated assessment

`docker-compose.assessment.yml` is a separate, opt-in configuration. Static inspection and tests confirm:

- 768 MiB memory and memory-swap limits;
- `network_mode: none`;
- no secrets, ports, API dependency, or serving-registry mount;
- read-only source and historical-input mounts;
- a separate writable output mount;
- a required `--approve-real-training` flag in `src/assessment_runner.py`;
- no automatic candidate registration, promotion, or API activation.

The selected `ASSESSMENT_OUTPUT_DIR` is operator-supplied and is not programmatically checked against the host `models` directory. Before any assessment, select a fresh output directory outside the serving model tree and verify that separation. No assessment was started.

`scripts/monitor-assessment.ps1` parsed successfully. It targets only a container with the assessment label and does not stop it unless `-AllowStop` is supplied.

## Verification results

### Executed in this review

| Check | Result |
|---|---|
| Flake8 on the eight changed Python files | **Passed**, zero violations |
| Focused host pytest (`test_activation_approval`, `test_assessment_config`, `test_training_deadline`, `test_btc_dag`) | **31 passed, 7 skipped, 0 failed** |
| Existing Airflow 3.4.0 container DAG tests | **9 passed, 0 skipped, 0 failed** |
| PowerShell parser for `monitor-assessment.ps1` | **Passed** |
| Base Compose, approval override merge, and assessment Compose static validation | **Passed** |
| VS Code diagnostics on changed Python files | **No errors** |

The seven host skips are the Airflow-dependent cases; the same DAG checks were run inside the existing Airflow API container. Those tests import and inspect the DAG and use mocks; they do not execute DAG tasks, fetch data, train, or reload a model.

### Not rerun

- The full Windows regression suite was not run; available Windows RAM was low.
- Hosted GitHub Actions and remote GHCR tags were not queried. The supplied project status reports hosted CI success and publication of `latest` and commit-SHA tags; those remain user-reported results, not fresh verification in this review.
- The persisted Airflow run count was not queried in this review. The supplied current state is paused with zero runs; this review did not unpause or trigger the DAG.
- The previous Codex session reported **39 passed, 7 Airflow-only skipped** for focused tests and **87 passed, 7 skipped, 3 deselected** for a broader lightweight run. Those earlier results were not repeated or independently verified here.

## Runtime and model integrity

At the final check, all six Stage 2 services were healthy:

- `mlops-a3-stage2-postgres-1`
- `mlops-a3-stage2-airflow-api-server-1`
- `mlops-a3-stage2-airflow-dag-processor-1`
- `mlops-a3-stage2-airflow-scheduler-1`
- `mlops-a3-stage2-api-1`
- `mlops-a3-stage2-worker-1`

The API health endpoint returned ready and model version `20261118T202426Z-9d0c0ad7`. The deployment-state file was absent, so the API is serving its configured pinned version; no activation state was written.

Checksum comparison against available registry baselines:

- `model.joblib` SHA-256 matches `complete.json`.
- The configured historical CSV SHA-256 matches `metadata.json`'s `data_sha256`.
- This older `complete.json` contains only `model_version` and `model_sha256`; it does not provide completion-record hashes for metadata, metrics, forecast, or data.

The scheduler's `BTC_PIPELINE_PHASE2_ENABLED` value is `false`. Its approval mount is absent. No model or history artifact was modified.

### Resource snapshot

Windows available memory was about **0.49 GiB** at the first check, recovered to **774 MiB** after the focused checks, and was **721 MiB** at the final snapshot. Docker exposes about **3.76 GiB** total memory; the six running services were using roughly 1 GiB in the initial snapshot. The final Windows value is only 21 MiB above the assessment monitor's 700 MiB stop threshold and is not comfortable headroom for a 768 MiB fitting container. No Docker memory limit was changed.

## CI, repository, and image references

- Repository: <https://github.com/sobia0730/mlops-a3>
- Reported GHCR tags: `ghcr.io/sobia0730/mlops-a3:latest` and a commit-SHA tag.
- Local HEAD at review: `83cb1c03d6e35c1d9d2e49ae0b1605ca98b5d029`; its corresponding GHCR tag would be `ghcr.io/sobia0730/mlops-a3:83cb1c03d6e35c1d9d2e49ae0b1605ca98b5d029`. Remote tag presence was not checked.
- The workflow `.github/workflows/ci_cd.yml` remains unchanged. Its publish job is gated on `workflow_dispatch`, the `main` branch, and successful CI. This workflow was inspected locally; no GitHub operation was performed.
- The running API and worker use `btc-api:phase3-build-20261120-1433`.

## Remaining blockers and recommended steps

1. Restore materially more Windows memory before any real fitting. Recheck both Windows availability and Docker/container headroom immediately before a separately approved assessment.
2. Select and verify a fresh assessment output location outside `models`; keep the historical input read-only and use only approved data.
3. Keep the assessment isolated: explicit opt-in flag, no network, no secrets, no serving registry, no API activation. Capture its resource counters and review results before considering any production DAG work.
4. Keep the BTC DAG paused and its execution gate false until all approvals are separately granted.
5. Before a production run, provide a human-controlled approval workflow that reviews the registered candidate before activation. The expected approval file is `/run/btc-approvals/<run_key>.json`, with exactly:

   ```json
   {
     "schema_version": 1,
     "dag_id": "btc_etl_pipeline",
     "run_key": "<registered run key>",
     "model_version": "<exact candidate version>",
     "model_sha256": "<candidate model SHA-256>",
     "issued_at": "<UTC timestamp>",
     "expires_at": "<UTC timestamp within 24 hours>"
   }
   ```

   The host approval directory must be protected and mounted read-only to the scheduler using the optional override. No approval file has been created.
6. Only after explicit approval, decide whether to use the current fail-closed activation failure followed by a human-reviewed task retry, or design a dedicated waiting/approval gate. Then separately approve enabling execution, unpausing, and triggering a real DAG run.

### Member 2 delegation

Member 2 can take the separate Kubeflow/Kubernetes scope, architecture/viva slides, and report screenshot formatting. Keep credentials, exact-candidate approval, real BTC execution, and model activation under Member 1's explicit control.

## Safe screenshot commands

Run only the evidence commands appropriate to current memory headroom. Capture the terminal or browser with **Win+Shift+S**; never show tokens, secret-file contents, or authorization headers.

```powershell
Set-Location 'C:\Users\Dell\Desktop\mlops-a3'

# Current services and API model identity
docker ps --format '{{.Names}}|{{.Status}}'
Invoke-RestMethod -Uri 'http://127.0.0.1:5002/health' |
    Select-Object status,ready,model_version | Format-List

# Focused synthetic/mocked test evidence
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider `
  tests\test_activation_approval.py tests\test_assessment_config.py `
  tests\test_training_deadline.py tests\test_btc_dag.py

# Read-only Airflow DAG structure evidence; no task is triggered
Get-Content -Raw .\tests\test_btc_dag.py |
  docker exec -i -e BTC_DAG_FILE=/opt/airflow/dags/btc_etl_pipeline.py `
    mlops-a3-stage2-airflow-api-server-1 python -

# Airflow graph and hosted CI pages
Start-Process 'http://127.0.0.1:8080/dags/btc_etl_pipeline/grid'
Start-Process 'https://github.com/sobia0730/mlops-a3/actions'
```
