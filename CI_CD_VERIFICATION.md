# Part B3/B4 — local CI/CD configuration

## Implemented behavior

`.github/workflows/ci_cd.yml` uses GitHub-hosted Ubuntu 24.04, Python 3.13.6,
development dependencies, pip check, workflow checks, flake8, pytest, a Docker
build and a disposable synthetic container smoke test. It runs for pushes to main
and pull requests. Steps fail normally; failures prevent dependent publishing.

The separate GHCR publish job runs only after successful CI on a push to main.
It uses the automatic GITHUB_TOKEN with packages:write scoped to that job and
publishes full commit-SHA and latest tags. Pull-request CI has contents:read only,
no registry login, and no publishing secret references. Checkout credential
persistence is disabled. No pull_request_target trigger is used.

Publishing will become automatic for successful main pushes once the workflow is
uploaded and repository/package permissions allow it. No publishing occurred
locally. Git initialization, remote setup, pushes and package visibility changes
require separate approval. Nothing here deploys an image or enables the BTC DAG.

## Smoke-test isolation

Run `scripts/ci_smoke.py` only on a disposable hosted runner. It creates a temporary
synthetic constant estimator and synthetic history/metrics, mounts that directory
read-only, starts a uniquely named container, and checks /health, /predict,
/metrics and UID 10001. It uses a dynamically assigned localhost port, 512 MiB
memory cap and a read-only container root. Its finally block removes only its own
container; temporary fixtures are then removed. No production models, Compose
volumes, real credentials, market downloads, registration or reload routes are
used. The constant estimator fit is solely synthetic fixture preparation.

Synthetic zero metrics are NOT Bitcoin model performance evidence. No production
model artifacts are included in the image. Pytest also uses temporary synthetic
fixtures; its small model fits run on the hosted runner, not the laptop.

Six real Airflow structure checks will skip in host CI because Airflow is not in
the Python 3.13 development dependencies. Their prior eight-check Airflow runtime
verification is separate evidence; this workflow does not reproduce it.

## Executed local checks

Approved installation into .venv: flake8 7.3.0 and PyYAML 6.0.3, plus flake8's
mccabe 0.7.0, pycodestyle 2.14.0 and pyflakes 3.4.0 dependencies.

```powershell
.\.venv\Scripts\python.exe -B scripts/validate_ci.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m flake8 app src dags tests scripts gunicorn.conf.py --statistics --count
```

Workflow YAML parsing, configuration assertions, helper AST syntax checks and pip
check passed. This is not GitHub's complete expression/schema validation engine.
Checkpoint B3-3 resolved all seven existing-source violations through approved
minimal formatting/import changes. SDK initialization and test assertions were
preserved; no lint rules were suppressed. At checkpoint B3-4 the configured
flake8 command was rerun successfully: **0 violations**. Workflow/helper validation
also passed again. Pip check passed at B3-2; it was not rerun at B3-4.

| Original file and line | Resolved violation |
| --- | --- |
| app/app.py:168 | E128 continuation indentation |
| app/model_service.py:266 | E501 line length |
| tests/test_api.py:84 | E127 continuation indentation |
| tests/test_btc_dag.py:16 | E501 line length |
| tests/test_btc_dag.py:46 | F401 airflow.sdk imported but unused |
| tests/test_pipeline_steps.py:110 | E306 blank line before nested definition |
| tests/test_pipeline_steps.py:231 | E306 blank line before nested definition |

The prior lint blocker is resolved. The SDK import was replaced with
`importlib.import_module("airflow.sdk")`, preserving initialization behavior.

Focused tests executed at B3-3:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_pipeline_steps.py tests/test_btc_dag.py
```

Result: **27 passed, 6 skipped, 0 failed** in 28.61 seconds. The six skips require
the real Airflow environment. Syntax validation passed for all five modified
files. These are prior checkpoint results, not newly executed tests at B3-4.

No full local pytest suite, synthetic smoke artifact preparation, container smoke
test, Docker build, registry login/push or GitHub workflow execution was performed
for these CI checkpoints. The laptop's low RAM is the reason heavy verification
is deferred to hosted CI. Hosted GitHub Actions execution and Docker publishing
remain pending.

## Hosted verification and report screenshots (pending)

| Section | Location/command | Expected result | Word heading / caption |
| --- | --- | --- | --- |
| B3 | Above local validation commands | YAML/helper checks pass and flake8 reports zero violations; pip check passed at B3-2 | CI Configuration Validation / Local workflow and lint checks pass after seven minimal source fixes. |
| B3 | GitHub repository → Actions → BTC CI and GHCR publishing → ci | Green lint, pytest, Docker build and smoke steps once executed | Automated CI / Hosted CI validates dependencies, synthetic tests and container behavior. |
| B3 | Expand Synthetic unit and API tests | Actual passed/skipped counts from that run | Automated Test Evidence / Hosted pytest results; Airflow-only skips are explicit. |
| B3 | Expand Isolated synthetic container smoke test | Synthetic CI smoke passed message | Container Verification / Disposable synthetic artifacts validate API readiness and seven forecast dates. |
| B4 | Successful main-push run → publish | SHA and latest pushes succeed | Registry Publishing / GHCR publishing follows successful main-branch CI. |
| B4 | GitHub repository/account → Packages → image versions | Actual SHA and latest tags | Versioned Image Delivery / GHCR records commit-addressed and latest image tags. |

Capture only actual run results. Never screenshot credential values or present
synthetic metrics as real BTC evaluation. Public package visibility is not changed
by these files and requires separate approval.

## Remaining limitations

The project is not a Git repository and has no connected remote. Workflow runtime,
action execution, Linux dependency resolution, image build/smoke behavior and
publishing remain unexecuted. Third-party action references use explicit release
tags rather than immutable commit hashes. Runtime transitive dependencies and the
Python image digest are not fully locked. Registry publishing rebuilds from the
same checkout and requirements after CI; it does not transfer the exact tested
image between jobs.
