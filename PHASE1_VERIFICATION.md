# Phase 1 observed verification

Verified on 19 November 2026 in Asia/Karachi (artifact timestamps are UTC).
These are observed command results, not screenshots or promises of future accuracy.

## Environment

Python 3.13.6, NumPy 2.3.2, pandas 2.3.2, scikit-learn 1.7.2,
joblib 1.5.2, yfinance 0.2.66, pytest 9.2.0.
The user approved installing missing yfinance and pytest and their dependencies.
The initial sandbox installation failed on network access; the approved retry succeeded.
Pip updated certifi as a dependency. No unrelated dependency repair was attempted.

## Executed checks

| Check | Observed result |
|---|---|
| `python -m compileall -q src tests` | Passed |
| `python -m pytest -q` | Final run: 15 passed in 11.62 seconds |
| Live `src.etl_fetch` | Succeeded after a provider timeout; 4,339 daily OHLCV records |
| `src.preprocess` | Passed; dates 2015-01-01 through 2026-11-17 |
| `src.features` | 4,302 eligible labeled origins, 14 features, seven targets |
| `src.train_forecast` | Saved complete model and passed validation registration gate |
| `src.predict` after artifact load | Seven positive predictions dated 2026-11-18 through 2026-11-24 |
| `python -m pip check` | Failed on existing unrelated Selenium/typing-extensions incompatibility |

Earlier test attempts encountered Windows temp-directory permissions. Tests now
allocate unique workspace-local temporary directories; pytest cache is disabled.
An initial exact floating-point equality assertion was corrected to a tight
relative numerical tolerance. The final suite passed without warnings.

The ingestion cutoff was 2026-11-18 00:00 UTC, exclusive. At retrieval time
(2026-11-18 20:22 UTC), the November 18 candle was incomplete. November 17 is
therefore the correct latest completed origin, despite the local Karachi date
already being November 19.

## Real-data artifacts

- Raw: `models/data/raw/20261118T202249Z-2c17cd65/btc_usd_daily.csv`
- Processed: `models/data/processed/20261118T202249Z-2c17cd65/btc_usd_daily.csv`
- Model: `models/registry/20261118T202426Z-9d0c0ad7/`
- Eligibility: `models/registrations/20261118T202426Z-9d0c0ad7.json`

Test origin: November 10; targets: November 11–17, 2026.

| Metric | Random Forest | Persistence |
|---|---:|---:|
| MAE (USD) | 4,444.29 | 6,255.70 |
| RMSE (USD) | 4,962.47 | 7,120.78 |
| MAPE (%) | 6.7591 | 9.5415 |

Promotion eligibility was determined using the three earlier validation windows,
not this test week. The saved model was subsequently refit on all labeled history.
These test metrics belong to the evaluation fit and are not future accuracy claims.

## Inspect this saved run without downloading or retraining

```powershell
$processed = 'models/data/processed/20261118T202249Z-2c17cd65/btc_usd_daily.csv'
$modelDirectory = 'models/registry/20261118T202426Z-9d0c0ad7'
Import-Csv $processed | Select-Object -Last 7 | Format-Table
python -m src.features --data $processed
Get-Content (Join-Path $modelDirectory 'metadata.json')
Get-Content (Join-Path $modelDirectory 'metrics.json')
python -m src.predict --version 20261118T202426Z-9d0c0ad7 --data $processed
python -m pytest -q
```

## Not executed or supplied

No screenshots were created. Follow `screenshots/README.md` to capture real output.
No fresh-venv installation was tested. The global Python environment has an
unrelated `selenium 4.35.0` requirement for `typing_extensions~=4.14.0`, while
`typing-extensions 4.16.0` is installed. This did not block the pipeline/tests.
No Flask, Docker, Airflow, Kubernetes, Kubeflow, CI/CD, Git initialization, commits,
pushes, remote repository edits, or Phase 2 work was performed.
