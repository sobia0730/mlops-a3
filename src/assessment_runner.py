"""Opt-in offline assessment; never publishes to the serving registry or API."""
import argparse
import json
import os
import re
import shutil
from pathlib import Path

from dags.btc_pipeline_contract import make_run_context
from .assessment_paths import resolve_assessment_output
from .pipeline_steps import PipelineRun
from .worker_service import _run_training_separately


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approve-real-training", action="store_true", required=True)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    assessment_id = os.environ.get("ASSESSMENT_ID", "")
    if not re.fullmatch(r"[a-f0-9]{12}", assessment_id):
        raise ValueError("Assessment requires a unique 12-character lowercase hex ID")
    store = resolve_assessment_output(os.environ.get("PIPELINE_STORE", "/app/pipeline"))
    artifact_root = resolve_assessment_output(os.environ.get("ARTIFACT_ROOT", "/app/pipeline"))
    if artifact_root != store:
        raise ValueError("Assessment artifacts must use the isolated output volume")
    if not store.is_dir() or not os.access(store, os.W_OK) or any(store.iterdir()):
        raise ValueError("Assessment requires an existing fresh empty output directory")
    context = make_run_context("btc_isolated_assessment", args.run_id, args.cutoff)
    run = PipelineRun(store, context)

    def copy_input(**kwargs):
        destination = Path(os.environ["ARTIFACT_ROOT"]) / "input.csv"
        shutil.copyfile("/assessment-input/history.csv", destination)
        return destination

    try:
        run.fetch(fetcher=copy_input)
        run.validate_preprocess()
        run.engineer_features()
        _run_training_separately(store, context)
        evaluation = run.inspect_evaluation()
        print(json.dumps({"assessment_only": True, "run_key": context["run_key"],
                          "promotion_passed": evaluation["promotion_passed"],
                          "manifest": str(run.manifest_path)}))
    finally:
        counters = {}
        for name in ("memory.peak", "memory.events"):
            path = Path("/sys/fs/cgroup") / name
            if path.exists():
                counters[name] = path.read_text()
        (store / "resource-counters.json").write_text(json.dumps(counters), encoding="utf-8")


if __name__ == "__main__":
    main()
