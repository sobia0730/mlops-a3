"""Lightweight local checks; not a replacement for GitHub's workflow engine."""
import ast
from pathlib import Path

import yaml


def main():
    root = Path(__file__).resolve().parents[1]
    # BaseLoader preserves GitHub's 'on' key (YAML 1.1 otherwise treats it as bool).
    workflow = yaml.load((root / ".github/workflows/ci_cd.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["on"] == {"push": {"branches": ["main"]}, "pull_request": "", "workflow_dispatch": ""}
    assert workflow["permissions"] == {"contents": "read"}
    ci = workflow["jobs"]["ci"]
    publish = workflow["jobs"]["publish"]
    assert ci["runs-on"] == publish["runs-on"] == "ubuntu-24.04"
    assert "permissions" not in ci
    assert publish["needs"] == "ci"
    assert publish["if"] == (
        "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main' "
        "&& needs.ci.result == 'success'")
    assert publish["permissions"] == {"contents": "read", "packages": "write"}
    assert ci["env"]["BTC_PIPELINE_PHASE2_ENABLED"] == "false"
    assert any(step.get("with", {}).get("python-version") == "3.13.6" for step in ci["steps"])
    ci_text = str(ci)
    for command in ["pip install -r requirements-dev.txt", "pip check", "flake8",
                    "pytest -q", "docker build -f app/Dockerfile", "scripts/ci_smoke.py"]:
        assert command in ci_text, command
    assert "secrets." not in ci_text and "docker push" not in ci_text
    publish_text = str(publish)
    for fragment in ["secrets.GITHUB_TOKEN", "--password-stdin", "$IMAGE:$GITHUB_SHA", "$IMAGE:latest"]:
        assert fragment in publish_text, fragment
    for job in [ci, publish]:
        checkout = job["steps"][0]
        assert checkout["with"]["persist-credentials"] == "false"
        assert checkout["with"]["ref"] == "${{ github.sha }}"
        assert "continue-on-error" not in str(job)
    for filename in ["scripts/ci_smoke.py", "scripts/validate_ci.py"]:
        ast.parse((root / filename).read_text(), filename=filename)
    print("Workflow YAML, safety configuration, required stages, and helper syntax passed.")
    print("GitHub expression validation and runtime execution remain unverified.")


if __name__ == "__main__":
    main()
